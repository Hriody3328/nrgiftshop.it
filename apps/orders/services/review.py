"""The review flag (O8): a flag, not a status. While it is set, Ship, Ready and Deliver are
blocked. Only the owner clears it, and clearing it never writes money (V14)."""

from django.db import transaction
from django.utils.translation import gettext_noop

from ..errors import Msg, ValidationFailed
from ..models import Order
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
        )
    return True


def clear_review(order: Order | int, *, actor: Actor, reason: str) -> Order:
    """Owner only. Clears the flag, then tries the automatic confirm (a fully paid A order that
    was held back confirms now). Writes no money."""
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
        locked.needs_review = False
        locked.review_reason = ""
        locked.save(update_fields=["needs_review", "review_reason"])
        add_event(locked, "review_cleared", actor=who, reason=reason)
        log(who, "order.review_cleared", locked, {})
        try_auto_confirm(locked)
        return locked
