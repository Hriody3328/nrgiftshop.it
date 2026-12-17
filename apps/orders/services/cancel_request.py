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

from .. import emails
from ..emails import portal_order_url
from ..errors import Msg, OrderError, TransitionRefused, ValidationFailed
from ..models import CancelRequestOutcome, Order, OrderStatus
from ..selectors import cancel_request_is_open
from ._common import Actor, add_event, alert_portal_users, fresh_actor, lock_order, log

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
            url=portal_order_url(order),
        )
        return CancelRequest(order)


def decline_cancellation(order: Order | int, *, actor: Actor, reason: str) -> Order:
    """Staff or owner declines an open request: the order goes ahead. The staff text stays in the
    timeline event (the privacy notice says so); the customer gets a neutral mail without it.
    Raises CancelNotAllowed (not New / Confirmed, or no open request), ValidationFailed (reason),
    PermissionDeniedError (actor)."""
    text = (reason or "").strip()
    if not text:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        if not cancel_request_is_open(locked):
            raise CancelNotAllowed(Msg(gettext_noop("This status change is not allowed.")))
        locked.cancel_request_closed_at = timezone.now()
        locked.cancel_request_outcome = CancelRequestOutcome.DECLINED
        locked.save(update_fields=["cancel_request_closed_at", "cancel_request_outcome"])
        add_event(locked, "cancel_request_declined", actor=who, reason=text)
        log(who, "order.cancel_request_declined", locked, {})
        emails.cancel_declined(locked)
        return locked
