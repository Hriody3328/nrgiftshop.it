"""Create, approve and reject a return (plan-012 slice A). Nothing moves here: no stock, no
money; receiving and refunding have their own services.

    lock_order -> (lock_return) -> fresh_actor -> not the actor's own order -> replay?
    -> rules -> write -> event -> log

A return created by the owner starts approved; one created by staff waits for the owner. Staff
may not go outside the return window or return a non-returnable product; the owner may, with a
reason. A repeat of a step that is already done returns the row and writes nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.actors import is_owner
from apps.core.validators import clean_line

from .. import return_selectors
from ..emails import portal_return_url
from ..errors import (
    DuplicateEntry,
    Msg,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from ..models import (
    CustomerReturn,
    CustomerReturnLine,
    Order,
    OrderLine,
    OrderStatus,
    ReturnOrigin,
    ReturnReason,
    ReturnStatus,
)
from ._common import Actor, alert_owners, forbid_own_order, fresh_actor, lock_order
from ._returns_common import lock_return, return_event, return_log, return_order_id

MAX_LINES = 50
NOTE_MAX = 500
REASON_MAX = 300
RETURNABLE_STATUSES = (OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED)


@dataclass(frozen=True)
class LineAsk:
    order_line_id: int
    qty: int


def _bad(field: str, text: str) -> ValidationFailed:
    return ValidationFailed(errors={field: [Msg(text)]})


def clean_text(value: str, max_len: int, field: str) -> str:
    try:
        return clean_line(value, max_len)
    except ValidationError:
        raise _bad(field, gettext_noop("This text is too long.")) from None


def _clean_lines(lines: Sequence[LineAsk]) -> list[LineAsk]:
    if not 1 <= len(lines) <= MAX_LINES:
        raise ValidationFailed(
            errors={"lines": [Msg(gettext_noop("Add from 1 to %(n)d products."), n=MAX_LINES)]}
        )
    seen: set[int] = set()
    for i, ask in enumerate(lines):
        if not isinstance(ask.qty, int) or ask.qty < 1:
            raise _bad(f"lines.{i}.qty", gettext_noop("Enter a quantity of 1 or more."))
        if ask.order_line_id in seen:
            raise _bad(f"lines.{i}.line", gettext_noop("Each product can be listed once."))
        seen.add(ask.order_line_id)
    return list(lines)


def _replay(entry_key: UUID, who: Actor, order_id: int) -> CustomerReturn | None:
    """A key is found only among the caller's own returns of this order; another user's key, or
    the caller's key used for another order, is a 409 that reveals nothing."""
    row = CustomerReturn.objects.filter(entry_key=entry_key).first()
    if row is None:
        return None
    if row.created_by_id != getattr(who, "pk", None) or row.order_id != order_id:
        raise DuplicateEntry()
    return row


def _flag_tax_free(ret: CustomerReturn) -> CustomerReturn:
    """`ret.tax_free_warning`: the sale has a live Tax Free record the owner must correct by
    hand (the system never changes it)."""
    ret.tax_free_warning = return_selectors.has_live_tax_free(ret.order_id)  # type: ignore[attr-defined]
    return ret


def create_return(
    *,
    actor: Actor | None,
    entry_key: UUID,
    order_id: int,
    lines: Sequence[LineAsk],
    reason: str,
    note: str = "",
    exception_reason: str = "",
) -> tuple[CustomerReturn, bool]:
    """A return made in the portal: (return, created). The returned row also carries
    `tax_free_warning` (bool).

    The same `entry_key` from the same user for the same order returns the first return with
    created=False. Raises PermissionDeniedError (not staff / owner, own order), ValidationFailed
    (`order`, `reason`, `note`, `exception_reason`, `lines`, `lines.<i>.qty`, `lines.<i>.line`),
    TransitionRefused (order not delivered; staff outside the window or with a non-returnable
    product), DuplicateEntry."""
    if not isinstance(entry_key, UUID):
        raise TypeError("entry_key must be a UUID")
    if reason not in ReturnReason.values:
        raise _bad("reason", gettext_noop("Choose a reason."))
    text = clean_text(note, NOTE_MAX, "note")
    exception = clean_text(exception_reason, REASON_MAX, "exception_reason")
    asks = _clean_lines(lines)
    with transaction.atomic():
        order = lock_order(order_id)
        who = fresh_actor(actor)
        forbid_own_order(order, who)
        if (found := _replay(entry_key, who, order.pk)) is not None:
            return _flag_tax_free(found), False
        if order.status not in RETURNABLE_STATUSES:
            raise TransitionRefused(Msg(gettext_noop("Only a delivered order can be returned.")))
        order_lines, outside, non_returnable = _check_lines(order, asks)
        owner = is_owner(who)
        if outside or non_returnable:
            if not owner:
                raise TransitionRefused(
                    Msg(
                        gettext_noop(
                            "Only the owner can return items outside the return window or "
                            "marked as not returnable."
                        )
                    )
                )
            if not exception:
                raise _bad("exception_reason", gettext_noop("Give the reason for the exception."))
        else:
            exception = ""
        now = timezone.now()
        ret = _insert(
            entry_key,
            asks,
            order_lines,
            order=order,
            status=ReturnStatus.APPROVED if owner else ReturnStatus.REQUESTED,
            origin=ReturnOrigin.PORTAL,
            reason=reason,
            staff_note=text,
            outside_window=outside,
            non_returnable=non_returnable,
            exception_reason=exception,
            created_by=who,
            created_at=now,
            approved_at=now if owner else None,
            approved_by=who if owner else None,
        )
        if ret is None:  # lost the UNIQUE(entry_key) race
            found = _replay(entry_key, who, order.pk)
            if found is None:
                raise RuntimeError("entry_key conflict without a row")
            return _flag_tax_free(found), False
        return_event(order, ret, "return_requested", actor=who, data={"origin": ret.origin})
        if owner:
            return_event(order, ret, "return_approved", actor=who)
        return_log(
            who,
            "order.return_created",
            order,
            ret,
            {
                "status": ret.status,
                "reason": ret.reason,
                "lines": len(asks),
                "qty": sum(a.qty for a in asks),
                "outside_window": outside,
                "non_returnable": non_returnable,
            },
        )
        if not owner:
            alert_owners(
                f"return-new:{ret.pk}",
                "Return to approve",
                f"Return {ret.number} for order {order.number} waits for approval.",
                url=portal_return_url(ret.number),
            )
    return _flag_tax_free(ret), True


def _check_lines(order: Order, asks: list[LineAsk]) -> tuple[dict[int, OrderLine], bool, bool]:
    """Under the order lock: every asked line is on the order and has the units left. Returns the
    order lines, whether the window is over and whether a product is not returnable."""
    order_lines = {
        ln.pk: ln
        for ln in OrderLine.objects.filter(order_id=order.pk).select_related("variant__product")
    }
    left = return_selectors.units_left(order)
    for i, ask in enumerate(asks):
        if ask.order_line_id not in order_lines:
            raise _bad(f"lines.{i}.line", gettext_noop("This product is not on the order."))
        if ask.qty > left[ask.order_line_id]:
            raise ValidationFailed(
                errors={
                    f"lines.{i}.qty": [
                        Msg(
                            gettext_noop("Only %(n)d can still be returned."),
                            n=left[ask.order_line_id],
                        )
                    ]
                }
            )
    outside = return_selectors.is_outside_window(order, now=timezone.now())
    non_returnable = any(not order_lines[a.order_line_id].variant.product.returnable for a in asks)
    return order_lines, outside, non_returnable


def _insert(
    entry_key: UUID,
    asks: list[LineAsk],
    order_lines: dict[int, OrderLine],
    **fields: object,
) -> CustomerReturn | None:
    """Savepoint insert of the return and its lines: None when another request won the
    UNIQUE(entry_key) race."""
    try:
        with transaction.atomic():
            ret = CustomerReturn.objects.create(entry_key=entry_key, **fields)
            ret.refresh_from_db(fields=["number"])  # the database wrote it (db_default)
            CustomerReturnLine.objects.bulk_create(
                CustomerReturnLine(
                    customer_return=ret,
                    order_line_id=ask.order_line_id,
                    variant_id=order_lines[ask.order_line_id].variant_id,
                    position=position,
                    qty=ask.qty,
                )
                for position, ask in enumerate(asks)
            )
            return ret
    except IntegrityError:
        if CustomerReturn.objects.filter(entry_key=entry_key).exists():
            return None
        raise


def _owner_step(
    return_id: int, actor: Actor | None, *, what: str
) -> tuple[Order, CustomerReturn, Actor]:
    """The locks and checks of an owner decision. Call it inside a transaction."""
    order = lock_order(return_order_id(return_id))
    ret = lock_return(order, return_id)
    who = fresh_actor(actor, owner_only=True, what=what)
    forbid_own_order(order, who)
    return order, ret, who


def _check_state(ret: CustomerReturn, expected_status: str, allowed: tuple[str, ...]) -> None:
    if ret.status != expected_status:
        raise StaleOrder(Msg(gettext_noop("This changed meanwhile: open it again.")))
    if ret.status not in allowed:
        raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))


def approve_return(return_id: int, *, actor: Actor | None, expected_status: str) -> CustomerReturn:
    """Owner: requested -> approved (the customer gets the instructions). An approved return is
    returned as it is. Raises ReturnNotFound, PermissionDeniedError, StaleOrder (the status is
    not `expected_status`), TransitionRefused."""
    with transaction.atomic():
        order, ret, who = _owner_step(return_id, actor, what="Approving a return")
        if ret.status == ReturnStatus.APPROVED:
            return ret
        _check_state(ret, expected_status, (ReturnStatus.REQUESTED,))
        ret.status = ReturnStatus.APPROVED
        ret.approved_at = timezone.now()
        ret.approved_by = who
        ret.save(update_fields=["status", "approved_at", "approved_by"])
        return_event(order, ret, "return_approved", actor=who)
        return_log(who, "order.return_approved", order, ret)
    return ret


def reject_return(
    return_id: int, *, actor: Actor | None, reason: str, expected_status: str
) -> CustomerReturn:
    """Owner: requested or approved -> rejected, with a reason the customer reads. Nothing
    moves. A rejected return is returned as it is. Raises ValidationFailed (`reason`),
    ReturnNotFound, PermissionDeniedError, StaleOrder, TransitionRefused."""
    text = clean_text(reason, REASON_MAX, "reason")
    with transaction.atomic():
        order, ret, who = _owner_step(return_id, actor, what="Rejecting a return")
        if ret.status == ReturnStatus.REJECTED:
            return ret
        if not text:
            raise _bad("reason", gettext_noop("Give a reason."))
        _check_state(ret, expected_status, (ReturnStatus.REQUESTED, ReturnStatus.APPROVED))
        ret.status = ReturnStatus.REJECTED
        ret.decision_reason = text
        ret.decided_by = who
        ret.finished_at = timezone.now()
        ret.save(update_fields=["status", "decision_reason", "decided_by", "finished_at"])
        return_event(order, ret, "return_rejected", actor=who)
        return_log(who, "order.return_rejected", order, ret)
    return ret


__all__ = [
    "MAX_LINES",
    "RETURNABLE_STATUSES",
    "LineAsk",
    "approve_return",
    "create_return",
    "reject_return",
]
