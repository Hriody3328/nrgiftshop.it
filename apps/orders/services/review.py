"""The review flag (O8): a flag, not a status. While it is set, Ship, Ready and Deliver are
blocked. Only the owner clears it, and clearing it never writes money (V14)."""

from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext_noop

from apps.accounts.models import CustomerProfile, Role, User
from apps.accounts.services import revoke_verified

from ..emails import portal_order_url
from ..errors import Msg, StaleOrder, TransitionRefused, ValidationFailed
from ..models import Channel, Order, OrderStatus
from ..selectors import balance, latest_flag_event_id
from ._common import (
    SYSTEM,
    Actor,
    add_event,
    alert_owners,
    forbid_own_order,
    fresh_actor,
    lock_order,
    log,
)

REASON_MAX = 200


def flag_review(order: Order | int, reason: str, actor: Actor = SYSTEM) -> bool:
    """Set the flag and alert the owners once. Idempotent: an order already flagged keeps its
    first reason and sends nothing. Returns True when it changed. Own transaction (savepoint
    when nested), so a caller that is about to fail can flag first."""
    reason = reason.strip()[:REASON_MAX] or "unspecified"
    with transaction.atomic():
        locked = lock_order(order)
        if locked.needs_review:
            return False
        locked.needs_review = True
        locked.review_reason = reason
        locked.save(update_fields=["needs_review", "review_reason"])
        event = add_event(locked, "review_flagged", actor=actor, reason=reason)
        log(actor, "order.review_flagged", locked, {"reason": reason})
        alert_owners(  # one alert per flag event: a second flag after a clear alerts again
            f"order-{locked.pk}-review-{event.pk}",
            "Order needs review",
            f"Order {locked.number} needs review: {reason}.",
            url=portal_order_url(locked),
        )
    return True


def clear_review(
    order: Order | int, *, actor: Actor, reason: str, expected_flag_event_id: int | None = None
) -> Order:
    """Owner only. Clears the flag, then tries the automatic confirm (a fully paid A order that
    was held back confirms now). A held counter sale goes to `complete_after_review` (plan-024:
    completed when paid in full), and an expired or cancelled one that holds money keeps its
    flag until the money is refunded. Writes no money.
    `expected_flag_event_id` is the id of the newest
    `review_flagged` event the owner saw (`latest_flag_event_id`, 0 for none): when the order now
    carries another flag, even one with the same code, `StaleOrder` is raised and nothing is
    cleared."""
    from ..transitions import try_auto_confirm  # transitions never imports this module

    reason = reason.strip()
    if not reason:
        raise ValidationFailed(
            errors={"reason": [Msg(gettext_noop("Give a reason."))]},
        )
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor, owner_only=True, what="Clearing a review flag")
        forbid_own_order(locked, who)
        if not locked.needs_review:
            return locked
        if expected_flag_event_id is not None and (
            latest_flag_event_id(locked) != expected_flag_event_id
        ):
            raise StaleOrder()
        store = locked.channel == Channel.STORE
        ended = locked.status in (OrderStatus.EXPIRED, OrderStatus.CANCELLED)
        if store and ended and balance(locked).paid != 0:
            raise TransitionRefused(
                Msg(gettext_noop("This sale has money on it. Refund it before clearing."))
            )
        locked.needs_review = False
        locked.review_reason = ""
        locked.save(update_fields=["needs_review", "review_reason"])
        add_event(locked, "review_cleared", actor=who, reason=reason)
        log(who, "order.review_cleared", locked, {})
        if store and locked.status == OrderStatus.NEW:
            from .counter_paypal import complete_after_review  # it imports this module

            return complete_after_review(locked, actor=who, reason=reason)
        try_auto_confirm(locked)
        return locked


def _placed_by_holder(order: Order) -> bool:
    """The account holder placed it: online while logged in, or in person at the counter."""
    return order.placed_while_logged_in or order.channel == Channel.STORE


def _has_own_basis(user_id: int, exclude_pk: int) -> bool:
    """True when the customer completed a paid order of their own besides `exclude_pk`, so their
    Verified does not rest on guest orders that were linked to the account later."""
    own = (
        Order.objects.filter(
            Q(placed_while_logged_in=True) | Q(channel=Channel.STORE),
            user_id=user_id,
            status__in=(OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED),
        )
        .exclude(pk=exclude_pk)
        .order_by("-pk")[:50]
    )
    return any(balance(o).paid > 0 for o in own)


def revoke_verified_or_flag(order: Order, cause: str) -> None:
    """A refusal or a reversal takes Verified away (O15), with one exception (M1, round 2).

    A guest order that was linked to the account later may have been placed by anyone who typed
    the email. When the customer also completed a paid order of their own, Verified stays, the
    order is flagged, and the owners get their own alert (the flag may already be set by a
    PayPal risk, which keeps its first reason). Without such an order Verified rests only on
    linked orders and is taken away, so the account holder cannot keep it through a guest order
    of their own. Staff accounts are never touched (no profile is created for them)."""
    if order.user_id is None:
        return
    user = User.objects.filter(pk=order.user_id).first()
    if user is None or user.role != Role.CUSTOMER:
        return
    if _placed_by_holder(order) or not _has_own_basis(user.pk, order.pk):
        revoke_verified(user, cause)
        return
    if not CustomerProfile.objects.filter(user_id=user.pk, verified=True).exists():
        return
    flag_review(order, f"{cause} on a linked guest order: check Verified by hand")
    alert_owners(
        f"order-{order.pk}-verified-check",
        "Check a Verified customer",
        f"Order {order.number}: {cause} on a guest order that was linked to a Verified customer "
        "later. Verified was kept because the customer has completed orders of their own. "
        "Check whether the customer placed this order.",
        url=portal_order_url(order),
    )
