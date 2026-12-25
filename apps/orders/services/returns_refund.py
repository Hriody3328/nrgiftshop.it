"""The money of a received return, and its end (plan-012 AC5-AC8).

`start_return_refund` (owner) plans the refund as parts, one per payment row plus at most one
credit for what was never paid, and books the manual and credit parts at once. PayPal parts stay
pending: `apps/payments` sends them (orders never imports payments) and calls back here with the
Order row locked (`claim_paypal_part`, `settle_paypal_part`, `fail_paypal_part`,
`mark_not_sent`). D0006: a PayPal part is completed only with the PayPal refund row the
verification gate wrote, and a return with a PayPal part becomes Refunded only that way.

Lock order: Order, the return, its parts, the payment rows (then refund attempts, in payments).
`_finish` runs once per return: cost rows, the order status, the Tax Free check, the event.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.translation import gettext_noop

from .. import hooks, return_selectors, transitions
from ..emails import portal_return_url
from ..errors import (
    Msg,
    PaymentInFlight,
    PaymentRefused,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from ..models import (
    RETURN_PAID_BACK,
    CustomerReturn,
    CustomerReturnLine,
    MoneyFormKey,
    Order,
    OrderCredit,
    OrderStatus,
    Payment,
    PaymentKind,
    ReturnLineCost,
    ReturnPartKind,
    ReturnPartStatus,
    ReturnRefund,
    ReturnStatus,
)
from ..owner_selectors import return_movement_costs
from ..selectors import balance
from . import ledger
from ._common import (
    SYSTEM,
    Actor,
    alert_owners,
    forbid_own_order,
    fresh_actor,
    lock_order,
)
from ._returns_common import lock_return, return_event, return_log, return_order_id
from .returns import NOTE_MAX, REASON_MAX, clean_text
from .review import flag_review
from .tax_free import review_on_ledger_change

ZERO = Decimal("0.00")
FINAL = (ReturnStatus.REFUNDED, ReturnStatus.CLOSED)
OPEN_PARTS = (ReturnPartStatus.PENDING, ReturnPartStatus.FAILED)
# `RefundAttempt.status` values (payments), read through the part's reverse relation
LIVE_ATTEMPTS = ("pending", "unknown")
AMOUNT_DIFFERS = "return_refund_amount_differs"


@dataclass(frozen=True)
class RefundPlan:
    """`paypal_parts` are pending: the caller sends each one, outside any transaction, with
    `note` (the text for the PayPal payer, may be empty)."""

    ret: CustomerReturn
    paypal_parts: list[ReturnRefund]
    note: str = ""


def _bad(field: str, text: str) -> ValidationFailed:
    return ValidationFailed(errors={field: [Msg(text)]})


def _done() -> StaleOrder:
    return StaleOrder(Msg(gettext_noop("This was already done.")))


def _allocations(raw: Mapping[int, Decimal]) -> dict[int, Decimal]:
    """{payment id: amount}, zero rows dropped."""
    out: dict[int, Decimal] = {}
    for payment_id, amount in raw.items():
        if not isinstance(amount, float) and amount == 0:
            continue
        out[payment_id] = ledger.parse_amount(amount, "alloc")
    return out


def _sources(
    locked: Order, alloc: dict[int, Decimal], paypal_left: Callable[[Payment], Decimal]
) -> list[tuple[Payment, Decimal]]:
    """Lock the payment rows of the order and check every allocation against what is left."""
    rows = {
        row.pk: row
        for row in Payment.objects.select_for_update(of=("self",))
        .filter(order_id=locked.pk)
        .order_by("id")
    }
    out: list[tuple[Payment, Decimal]] = []
    for payment_id in sorted(alloc):
        row = rows.get(payment_id)
        if row is None or row.kind != PaymentKind.PAYMENT:
            raise _bad("alloc", gettext_noop("This is not a payment of this order."))
        left = paypal_left(row) if row.method == "paypal" else ledger.row_left(row)
        if alloc[payment_id] > left:
            raise _bad(
                "alloc", gettext_noop("The amount is more than what is left of that payment.")
            )
        out.append((row, alloc[payment_id]))
    return out


def _shipping_allowed(locked: Order, ret: CustomerReturn) -> Decimal:
    """The delivery fee this return may also pay back: 0 when it may not, or when another return
    of the order already did (the rule of `refund_suggestion`)."""
    ret.order = locked
    return return_selectors.refund_suggestion(ret).shipping_fee


def start_return_refund(
    return_id: int,
    *,
    actor: Actor | None,
    total: Decimal,
    shipping: bool,
    adjust_reason: str = "",
    allocations: Mapping[int, Decimal],
    note: str = "",
    expected_paid: Decimal,
    expected_goods_value: Decimal,
    form_key: UUID,
    paypal_left: Callable[[Payment], Decimal],
) -> RefundPlan:
    """Owner: received -> refunding (with a PayPal part) or refunded (without).

    `total` is what the customer gets back, the unpaid part included: that part is written off as
    a credit first and `allocations` ({payment id: amount}) must add up to the rest.
    `paypal_left(capture row)` says what of a PayPal payment can still be refunded.

    Raises ValidationFailed (`total`, `alloc`, `adjust_reason`, `note`), ReturnNotFound,
    PermissionDeniedError, StaleOrder (old numbers, a used form key, already done),
    TransitionRefused, PaymentInFlight, PaymentRefused (overpaid order, more than is due)."""
    reason = clean_text(adjust_reason, REASON_MAX, "adjust_reason")
    payer_note = clean_text(note, NOTE_MAX, "note")
    with transaction.atomic():
        locked = lock_order(return_order_id(return_id))
        ret = lock_return(locked, return_id)
        who = fresh_actor(actor, owner_only=True, what="A refund")
        forbid_own_order(locked, who)
        if ret.status in (ReturnStatus.REFUNDING, ReturnStatus.REFUNDED):
            raise _done()
        if ret.status != ReturnStatus.RECEIVED:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        b = balance(locked)
        goods = ret.goods_value or ZERO
        ledger.check_expected(
            paid=(expected_paid, b.paid), goods_value=(expected_goods_value, goods)
        )
        ledger.use_form_key(locked, form_key, MoneyFormKey.Action.RETURN_REFUND)
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        if b.balance < 0:
            raise PaymentRefused(
                Msg(gettext_noop("The order is overpaid: fix it in the money panel first."))
            )
        value = ledger.parse_amount(total, "total")
        fee = _shipping_allowed(locked, ret) if shipping else ZERO
        # what the page suggests: goods and fee, capped at what the order counts as due
        changed = value != min(goods + fee, max(b.amount_due, ZERO))
        if changed and not reason:
            raise _bad("adjust_reason", gettext_noop("Give the reason for changing the amount."))
        if value > b.amount_due:
            raise PaymentRefused(
                Msg(gettext_noop("The refund is more than what the order still counts as due."))
            )
        credit_only = min(value, b.balance)
        money = value - credit_only
        sources = _sources(locked, _allocations(allocations), paypal_left)
        if sum((amount for _, amount in sources), ZERO) != money:
            raise _bad("alloc", gettext_noop("The amounts per payment must add up to the refund."))
        paypal = [(row, amount) for row, amount in sources if row.method == "paypal"]
        if (
            paypal
            and CustomerReturn.objects.filter(
                order_id=locked.pk, status=ReturnStatus.REFUNDING
            ).exists()
        ):
            raise TransitionRefused(
                Msg(gettext_noop("Finish the refund of the other return of this order first."))
            )
        now = timezone.now()
        if credit_only > 0:
            credit = OrderCredit.objects.create(
                order=locked, amount=credit_only, reason="return", created_by=who
            )
            ReturnRefund.objects.create(
                customer_return=ret,
                kind=ReturnPartKind.CREDIT,
                amount=credit_only,
                status=ReturnPartStatus.COMPLETED,
                credit=credit,
                finished_at=now,
            )
            hooks.fire_on_ledger_changed(locked)
        for row, amount in sources:
            if row.method == "paypal":
                continue
            refund, row_credit = ledger.book_manual_refund(
                locked,
                row,
                amount,
                text=f"Return {ret.number}",
                reason_code=ledger.RefundCode.RETURN.value,
                who=who,
                credit_reason="return",
                mail=False,
            )
            ReturnRefund.objects.create(
                customer_return=ret,
                kind=ReturnPartKind.MANUAL,
                source_payment=row,
                amount=amount,
                status=ReturnPartStatus.COMPLETED,
                refund_payment=refund,
                credit=row_credit,
                finished_at=now,
            )
        # Last: a ledger hook above must never see a PayPal part that has no attempt yet.
        parts = [
            ReturnRefund.objects.create(
                customer_return=ret,
                kind=ReturnPartKind.PAYPAL,
                source_payment=row,
                amount=amount,
            )
            for row, amount in paypal
        ]
        ret.refund_total = value
        # the goods are paid back first: only what is above them is the delivery fee
        ret.shipping_refund = min(fee, max(value - goods, ZERO))
        ret.adjust_reason = reason if changed else ""
        ret.decided_by = who
        fields = ["refund_total", "shipping_refund", "adjust_reason", "decided_by"]
        if parts:
            ret.status = ReturnStatus.REFUNDING
            fields.append("status")
        ret.save(update_fields=fields)
        data = {"amount": str(value), "paypal_parts": len(parts)}
        return_event(locked, ret, "return_refund_started", actor=who, data=data)
        return_log(who, "order.return_refund_started", locked, ret, data)
        if not parts:
            _finish(locked, ret, who)
    return RefundPlan(ret=ret, paypal_parts=parts, note=payer_note)


# --- PayPal parts: called by payments with the Order row locked ----------------------------------
def _lock_part(locked: Order, part_id: int) -> tuple[CustomerReturn, ReturnRefund]:
    return_id = (
        ReturnRefund.objects.filter(pk=part_id, customer_return__order_id=locked.pk)
        .values_list("customer_return_id", flat=True)
        .first()
    )
    if return_id is None:
        raise PaymentRefused(Msg(gettext_noop("This refund part cannot be sent.")))
    ret = lock_return(locked, return_id)
    part = ReturnRefund.objects.select_for_update(of=("self",)).get(pk=part_id)
    return ret, part


def _attempts(part: ReturnRefund, *statuses: str) -> bool:
    return part.refund_attempts.filter(status__in=statuses).exists()


def _stranded(part: ReturnRefund) -> bool:
    """The only attempts left are `unknown` ones PayPal gave a refund id for (besides failed
    ones): `release_unknown_refund` refuses those, so nothing else would ever free the part."""
    mine = part.refund_attempts
    if not mine.filter(status="unknown", paypal_refund_id__isnull=False).exists():
        return False
    return not mine.filter(
        Q(status__in=("pending", "completed")) | Q(status="unknown", paypal_refund_id__isnull=True)
    ).exists()


def claim_paypal_part(
    locked_order: Order, part_id: int, *, capture_id: int, amount: Decimal
) -> ReturnRefund:
    """Inside `start_refund`'s first transaction: the part that this refund attempt is for, set to
    pending. `capture_id` is the id of the captured Payment row.

    Raises PaymentInFlight (the part already has a live attempt), PaymentRefused (not a PayPal
    part of a refunding return for this capture and amount, or already refunded)."""
    ret, part = _lock_part(locked_order, part_id)
    if (
        ret.status != ReturnStatus.REFUNDING
        or part.kind != ReturnPartKind.PAYPAL
        or part.source_payment_id != capture_id
        or part.amount != amount
        or part.status not in OPEN_PARTS
    ):
        raise PaymentRefused(Msg(gettext_noop("This refund part cannot be sent.")))
    if _attempts(part, *LIVE_ATTEMPTS):
        raise PaymentInFlight(Msg(gettext_noop("This refund is already being processed.")))
    if _attempts(part, "completed"):  # waiting for the sync: never pay twice
        raise PaymentRefused(Msg(gettext_noop("This was already done.")))
    if part.status != ReturnPartStatus.PENDING:
        part.status = ReturnPartStatus.PENDING
        part.save(update_fields=["status"])
    return part


def settle_paypal_part(
    locked_order: Order, part_id: int, *, refund_payment_id: int, credit_id: int | None
) -> ReturnRefund:
    """The gate booked the verified PayPal refund of this part: link it. When no part is open any
    more the return is finished. On a return that is already finished (PayPal completed after a
    Drop) the part is only linked and the owner is told. A refund of another amount than the part
    (the gate books what PayPal did) is linked too, so the part cannot stay stuck, and the order
    is flagged. Idempotent."""
    ret, part = _lock_part(locked_order, part_id)
    if part.kind != ReturnPartKind.PAYPAL:
        raise PaymentRefused(Msg(gettext_noop("This refund part cannot be sent.")))
    if part.status == ReturnPartStatus.COMPLETED:
        return part
    refunded = (
        Payment.objects.filter(
            pk=refund_payment_id,
            order_id=locked_order.pk,
            kind=PaymentKind.REFUND,
            method="paypal",
            paypal_refund_id__isnull=False,
            related_payment_id=part.source_payment_id,
        )
        .values_list("amount", flat=True)
        .first()
    )
    if refunded is None:
        raise PaymentRefused(Msg(gettext_noop("This refund does not match the part.")))
    part.status = ReturnPartStatus.COMPLETED
    part.refund_payment_id = refund_payment_id
    part.credit_id = credit_id
    part.finished_at = part.finished_at or timezone.now()  # written once: a Drop set it
    part.save(update_fields=["status", "refund_payment", "credit", "finished_at"])
    if refunded != part.amount:
        _amount_differs(locked_order, ret, part, refunded)
    if ret.status in FINAL:
        data = {"part_id": part.pk, "amount": str(part.amount)}
        return_event(locked_order, ret, "return_refund_late", actor=SYSTEM, data=data)
        return_log(SYSTEM, "order.return_refund_late", locked_order, ret, data)
        alert_owners(
            f"return-late:{part.pk}",
            "Return refunded late",
            f"Return {ret.number} for order {locked_order.number}: PayPal completed a refund "
            "after the return was finished. Please check it.",
            url=portal_return_url(ret.number),
        )
    else:
        _finish_if_done(locked_order, ret, SYSTEM)
    return part


def _amount_differs(
    locked: Order, ret: CustomerReturn, part: ReturnRefund, refunded: Decimal
) -> None:
    data = {"part_id": part.pk, "amount": str(part.amount), "refunded": str(refunded)}
    return_event(locked, ret, AMOUNT_DIFFERS, actor=SYSTEM, data=data)
    return_log(SYSTEM, f"order.{AMOUNT_DIFFERS}", locked, ret, data)
    flag_review(locked, AMOUNT_DIFFERS)
    alert_owners(
        f"return-amount:{part.pk}",
        "Return refund has another amount",
        f"Return {ret.number} for order {locked.number}: PayPal refunded {refunded} EUR, the "
        f"return asked for {part.amount} EUR. Check it with the customer.",
        url=portal_return_url(ret.number),
    )


def fail_paypal_part(locked_order: Order, part_id: int) -> ReturnRefund:
    """pending -> failed: no attempt of this part is live or completed. Anything else is left as
    it is, so it is safe to call again. The return stays refunding (Send again or Drop)."""
    _ret, part = _lock_part(locked_order, part_id)
    if part.status == ReturnPartStatus.PENDING and not _attempts(part, *LIVE_ATTEMPTS, "completed"):
        part.status = ReturnPartStatus.FAILED
        part.save(update_fields=["status"])
    return part


def mark_not_sent(locked_order: Order, part_id: int) -> ReturnRefund:
    """`start_refund` raised before it wrote an attempt: pending -> failed. When an attempt was
    written after all, the part stays pending."""
    return fail_paypal_part(locked_order, part_id)


# --- the owner's exits ----------------------------------------------------------------------------
def drop_paypal_part(
    part_id: int, *, actor: Actor | None, reason: str, expected_status: str = "failed"
) -> ReturnRefund:
    """Owner: give up on a failed PayPal part, or on a stuck one (see `_stranded`; the order is
    then flagged, the gate rows stay). When no part is open any more the return ends: refunded if
    something was given back, else closed with this reason. A dropped part is returned as it is.

    Raises ValidationFailed (`reason`), PermissionDeniedError, StaleOrder, TransitionRefused,
    PaymentInFlight, PaymentRefused."""
    text = clean_text(reason, REASON_MAX, "reason")
    order_id = (
        ReturnRefund.objects.filter(pk=part_id)
        .values_list("customer_return__order_id", flat=True)
        .first()
    )
    if order_id is None:
        raise PaymentRefused(Msg(gettext_noop("This refund part cannot be sent.")))
    with transaction.atomic():
        locked = lock_order(order_id)
        ret, part = _lock_part(locked, part_id)
        who = fresh_actor(actor, owner_only=True, what="A refund")
        forbid_own_order(locked, who)
        if part.status == ReturnPartStatus.DROPPED:
            return part
        if not text:
            raise _bad("reason", gettext_noop("Give a reason."))
        if part.status != expected_status:
            raise StaleOrder(Msg(gettext_noop("This changed meanwhile: open it again.")))
        stranded = _stranded(part)
        droppable = part.status == ReturnPartStatus.FAILED or (
            stranded and part.status == ReturnPartStatus.PENDING
        )
        if not droppable or ret.status != ReturnStatus.REFUNDING:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        if not stranded and _attempts(part, *LIVE_ATTEMPTS, "completed"):
            raise PaymentInFlight(Msg(gettext_noop("This refund is already being processed.")))
        if part.status == ReturnPartStatus.PENDING:  # the status graph drops failed parts only
            part.status = ReturnPartStatus.FAILED
            part.save(update_fields=["status"])
        part.status = ReturnPartStatus.DROPPED
        part.drop_reason = text
        part.finished_at = timezone.now()
        part.save(update_fields=["status", "drop_reason", "finished_at"])
        data = {"part_id": part.pk}
        return_event(locked, ret, "return_part_dropped", actor=who, data=data)
        return_log(who, "order.return_part_dropped", locked, ret, data)
        if stranded:
            flag_review(locked, "return_dropped_unconfirmed", who)
            alert_owners(
                f"return-unconfirmed:{part.pk}",
                "Dropped refund may still happen",
                f"Return {ret.number} for order {locked.number}: a PayPal refund of "
                f"{part.amount} EUR was dropped, but PayPal knows it. Check PayPal.",
                url=portal_return_url(ret.number),
            )
        _finish_if_done(locked, ret, who, closing_reason=text)
    return part


def close_return(
    return_id: int, *, actor: Actor | None, reason: str, expected_status: str = "received"
) -> CustomerReturn:
    """Owner: received -> closed, finished with no money back. A closed return is returned as it
    is. Raises ValidationFailed (`reason`), ReturnNotFound, PermissionDeniedError, StaleOrder,
    TransitionRefused."""
    text = clean_text(reason, REASON_MAX, "reason")
    with transaction.atomic():
        locked = lock_order(return_order_id(return_id))
        ret = lock_return(locked, return_id)
        who = fresh_actor(actor, owner_only=True, what="Closing a return")
        forbid_own_order(locked, who)
        if ret.status == ReturnStatus.CLOSED:
            return ret
        if not text:
            raise _bad("reason", gettext_noop("Give a reason."))
        if ret.status != expected_status:
            raise StaleOrder(Msg(gettext_noop("This changed meanwhile: open it again.")))
        if ret.status != ReturnStatus.RECEIVED:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        ret.decision_reason = text
        ret.decided_by = who
        _finish(locked, ret, who)
    return ret


# --- the end --------------------------------------------------------------------------------------
def _finish_if_done(
    locked: Order, ret: CustomerReturn, who: Actor, *, closing_reason: str = ""
) -> None:
    parts = ReturnRefund.objects.filter(customer_return_id=ret.pk)
    if parts.filter(status__in=OPEN_PARTS).exists():
        return
    if not parts.filter(status=ReturnPartStatus.COMPLETED).exists():
        ret.decision_reason = closing_reason
    _finish(locked, ret, who)


def _finish(locked: Order, ret: CustomerReturn, who: Actor) -> None:
    """The one end of a return: refunded when a part completed, else closed (the caller set
    `decision_reason`). A second call on a finished return does nothing."""
    if ret.status in FINAL:
        return
    # the ledger hook of this transaction may have moved the order meanwhile
    locked.refresh_from_db(fields=["status", "needs_review"])
    given = ReturnRefund.objects.filter(
        customer_return_id=ret.pk, status=ReturnPartStatus.COMPLETED
    ).aggregate(s=Sum(RETURN_PAID_BACK))["s"]
    ret.status = ReturnStatus.REFUNDED if given else ReturnStatus.CLOSED
    ret.finished_at = timezone.now()
    ret.save(update_fields=["status", "finished_at", "decided_by", "decision_reason"])
    _write_costs(ret)
    _order_status(locked)
    review_on_ledger_change(locked)
    data = {"amount": str(given or ZERO)}
    name = "return_refunded" if given else "return_closed"
    return_event(locked, ret, name, actor=who, data=data)
    return_log(who, f"order.{name}", locked, ret, data)


def _write_costs(ret: CustomerReturn) -> None:
    costs = return_movement_costs(ret.pk)
    rows = []
    for line in CustomerReturnLine.objects.filter(customer_return_id=ret.pk).order_by("id"):
        cost = costs.get(line.pk)
        rows.append(
            ReturnLineCost(
                return_line=line,
                # damaged units keep their cost as a loss: only sellable stock is regained
                cost_reversed=cost.back_to_stock if cost else ZERO,
                value_weight=line.value or ZERO,
                cost_mixed_vat=bool(cost and cost.mixed_vat),
            )
        )
    ReturnLineCost.objects.bulk_create(rows)


def _order_status(locked: Order) -> None:
    """Partially returned / Returned, when the units of all finished returns say so."""
    locked.refresh_from_db(fields=["status"])
    if locked.status not in (OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED):
        return
    back, sold = transitions.returned_units(locked)
    if back <= 0:
        return
    target = OrderStatus.RETURNED if back >= sold else OrderStatus.PARTIALLY_RETURNED
    if target != locked.status:
        transitions.apply_transition(locked, target, SYSTEM)


__all__ = [
    "RefundPlan",
    "claim_paypal_part",
    "close_return",
    "drop_paypal_part",
    "fail_paypal_part",
    "mark_not_sent",
    "settle_paypal_part",
    "start_return_refund",
]
