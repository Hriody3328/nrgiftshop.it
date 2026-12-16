"""A customer asks to cancel their order (plan-007 F12, R12). The request is only recorded: the
order status does not change (approval is a staff action, plan-008 `start_cancel`).

The rate limit (5 per hour per user) is checked by the VIEW with `apps.core.ratelimit.check_all`
before the transaction, like every other customer write; this service stays pure.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import Role, User
from apps.core.validators import clean_line

from ..errors import Msg, OrderError, TransitionRefused, ValidationFailed
from ..models import Order, OrderStatus
from ._common import add_event, alert_portal_users, lock_order, log

REASON_MAX = 300
CANCELLABLE = (OrderStatus.NEW, OrderStatus.CONFIRMED)


class OrderNotFound(OrderError):
    """Not the customer's order, or no such order (the same answer for both). 404"""


class CancelNotAllowed(TransitionRefused):
    """The order is past New / Confirmed. 409"""


@dataclass(frozen=True)
class CancelRequest:
    order: Order
    already: bool = False


def request_cancellation(*, order_id: int, customer: User, reason: str = "") -> CancelRequest:
    """No status change. Idempotent. Raises OrderNotFound (not owner / missing),
    CancelNotAllowed (status not new/confirmed), ValidationFailed (reason)."""
    try:
        text = clean_line(reason, REASON_MAX)
    except ValidationError:
        raise ValidationFailed(
            errors={"reason": [Msg(gettext_noop("This text is too long."))]}
        ) from None
    with transaction.atomic():
        order = lock_order(order_id) if Order.objects.filter(pk=order_id).exists() else None
        who = User.objects.filter(pk=customer.pk, is_active=True, role=Role.CUSTOMER).first()
        if order is None or who is None or order.user_id != who.pk or order.channel != "online":
            raise OrderNotFound("No such order.")
        if order.status not in CANCELLABLE:
            raise CancelNotAllowed(Msg(gettext_noop("This status change is not allowed.")))
        if order.cancel_requested_at is not None:
            return CancelRequest(order, already=True)
        order.cancel_requested_at = timezone.now()
        order.cancel_request_reason = text
        order.save(update_fields=["cancel_requested_at", "cancel_request_reason"])
        # the free text stays on the order, never in the append-only event table
        add_event(order, "cancel_requested", actor=who, data={"has_reason": bool(text)})
        log(who, "order.cancel_requested", order, {"has_reason": bool(text)})
        alert_portal_users(
            f"cancel_req:{order.pk}",
            "Cancellation requested",
            f"Order {order.number} - cancellation requested.",
        )
        return CancelRequest(order)
