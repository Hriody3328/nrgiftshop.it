"""The one owner-alert helper for plan-006, and the money-risk recorder.

`flag_review` keeps the FIRST reason and is silent when the order is already flagged, so a
second, different money problem (a chargeback after a dashboard refund, ...) would vanish.
`money_risk` therefore always writes an `OrderEvent` and always alerts the owners (keyed by the
PayPal resource), whatever `flag_review` answered.
"""

from django.db import transaction

from apps.orders.emails import portal_order_url
from apps.orders.models import Order, OrderEvent
from apps.orders.paypal_events import PAYPAL_REVIEW_REASON
from apps.orders.services._common import SYSTEM, add_event, alert_owners
from apps.orders.services.review import flag_review


def alert(key: str, title: str, message: str, url: str = "") -> None:
    """Alert the owners once per `key` (own savepoint: the caller may be mid-transaction)."""
    with transaction.atomic():
        alert_owners(key, title, message, url)


def money_risk(order: Order, reason: str, *, key: str, title: str, message: str) -> bool:
    """Flag the order (first reason wins), ALWAYS record `reason` on the timeline and ALWAYS alert
    the owners. Call it with the Order row locked. Returns True only when this call set the
    flag. Idempotent per `key` (a tick that repeats the same finding adds nothing)."""
    if OrderEvent.objects.filter(order=order, type=PAYPAL_REVIEW_REASON, data__key=key).exists():
        return False
    flagged = flag_review(order, reason)
    add_event(
        order,
        PAYPAL_REVIEW_REASON,
        actor=SYSTEM,
        reason=reason[:300],
        data={"key": key, "newly_flagged": flagged},
    )
    alert(key, title, message, portal_order_url(order))
    return flagged
