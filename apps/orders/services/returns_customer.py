"""A customer asks to return units of their own delivered online order (plan-012 slice B). Only a
request: no stock, no money, no order status. The owner approves or rejects it in the portal.

The rate limit is checked by the VIEW before the transaction, like `cancel_request`.
"""

import unicodedata
from collections.abc import Sequence
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import Role, User

from ..emails import portal_return_url
from ..errors import DuplicateEntry, Msg, ReturnNotFound, TransitionRefused, ValidationFailed
from ..models import (
    Channel,
    CustomerReturn,
    Order,
    ReturnOrigin,
    ReturnReason,
    ReturnStatus,
)
from ._common import alert_portal_users, lock_order
from ._returns_common import return_event, return_log
from .returns import (
    NOTE_MAX,
    RETURNABLE_STATUSES,
    LineAsk,
    _check_lines,
    _clean_lines,
    _insert,
    _replay,
    clean_text,
)

# one open request per order (the database holds the same rule, ord_return_one_open_request)
OPEN = (ReturnStatus.REQUESTED, ReturnStatus.APPROVED)


def _open_request() -> TransitionRefused:
    return TransitionRefused(Msg(gettext_noop("A return of this order is already open.")))


def request_return(
    *,
    customer: User,
    order_id: int,
    entry_key: UUID,
    lines: Sequence[LineAsk],
    reason: str,
    note: str = "",
) -> tuple[CustomerReturn, bool]:
    """(return, created). The same `entry_key` for the same order gives the first return back.

    Raises ReturnNotFound (not their order, or none: the same answer), ValidationFailed (`reason`,
    `note`, `lines`, `lines.<i>.qty`, `lines.<i>.line`), TransitionRefused (not delivered, the
    window is over, a product that cannot be returned, a request already open), DuplicateEntry."""
    if not isinstance(entry_key, UUID):
        raise TypeError("entry_key must be a UUID")
    if reason not in ReturnReason.values:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Choose a reason."))]})
    # emoji are joined with invisible format characters, which `clean_text` refuses
    visible = "".join(ch for ch in note if unicodedata.category(ch) != "Cf")
    text = clean_text(visible, NOTE_MAX, "note")
    asks = _clean_lines(lines)
    with transaction.atomic():
        order = lock_order(order_id) if Order.objects.filter(pk=order_id).exists() else None
        who = User.objects.filter(pk=customer.pk, is_active=True, role=Role.CUSTOMER).first()
        if (
            order is None
            or who is None
            or order.user_id != who.pk
            or order.channel != Channel.ONLINE
        ):
            raise ReturnNotFound()
        if (found := _replay(entry_key, who, order.pk)) is not None:
            return found, False
        if order.status not in RETURNABLE_STATUSES:
            raise TransitionRefused(Msg(gettext_noop("Only a delivered order can be returned.")))
        if CustomerReturn.objects.filter(
            order_id=order.pk, origin=ReturnOrigin.CUSTOMER, status__in=OPEN
        ).exists():
            raise _open_request()
        order_lines, outside, non_returnable = _check_lines(order, asks)
        if outside:
            raise TransitionRefused(Msg(gettext_noop("The time to return this order is over.")))
        if non_returnable:
            raise TransitionRefused(Msg(gettext_noop("This product cannot be returned.")))
        try:
            ret = _insert(
                entry_key,
                asks,
                order_lines,
                order=order,
                status=ReturnStatus.REQUESTED,
                origin=ReturnOrigin.CUSTOMER,
                reason=reason,
                customer_note=text,
                created_by=who,
                created_at=timezone.now(),
            )
        except IntegrityError:
            raise _open_request() from None
        if ret is None:  # the key was used for another order at the same moment
            raise DuplicateEntry()
        # the free text stays on the row, never in the event, the log or the alert
        data = {"origin": ret.origin, "has_note": bool(text)}
        return_event(order, ret, "return_requested", actor=who, data=data)
        qty = sum(a.qty for a in asks)
        return_log(
            who,
            "order.return_requested",
            order,
            ret,
            {"reason": ret.reason, "lines": len(asks), "qty": qty, "has_note": bool(text)},
        )
        alert_portal_users(
            f"return-new:{ret.pk}",
            "Return to approve",
            f"Return {ret.number} for order {order.number}: asked by the customer.",
            url=portal_return_url(ret.number),
        )
        return ret, True
