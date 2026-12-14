"""Order expiry (F10, V13, V25): one job, one transaction per order, errors isolated."""

import logging
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from .. import hooks
from ..models import Order, OrderStatus
from ..selectors import balance
from ..transitions import apply_transition, close_with_credit
from ._common import SYSTEM, release_stock
from .review import flag_review

logger = logging.getLogger(__name__)

DONE, SKIPPED, FLAGGED, GONE = "expired", "skipped", "flagged", "gone"


def _expire_one(order_id: int, now: datetime) -> str:
    """Expire one order under its own lock. Re-reads status and `expires_at` under the lock,
    skips an order another worker holds, and never touches one with a payment in flight."""
    with transaction.atomic():
        order = (
            Order.objects.select_for_update(skip_locked=True)
            .filter(
                pk=order_id,
                status=OrderStatus.NEW,
                expires_at__lte=now,
                needs_review=False,
            )
            .first()
        )
        if order is None:
            return GONE
        if hooks.fire_has_payment_in_flight(order):
            return SKIPPED
        if balance(order).paid != 0:  # B deposit past the long window, or odd money
            flag_review(order, "expired_with_money")
            return FLAGGED
        hooks.fire_void_open_attempts(order, "expired")
        apply_transition(order, OrderStatus.EXPIRED, SYSTEM)
        release_stock(order)
        close_with_credit(order, "expired")
        return DONE


def expire_due(*, now: datetime | None = None) -> str:
    """Expire every New order whose `expires_at` has passed (A/B 30 min, C 48 h, B with its
    deposit the long window). Orders with a review flag are left to the owner. One order failing
    is logged, flagged once and does not stop the rest."""
    now = now or timezone.now()
    ids = list(
        Order.objects.filter(
            status=OrderStatus.NEW, expires_at__lte=now, needs_review=False
        ).values_list("id", flat=True)
    )
    counts = {DONE: 0, SKIPPED: 0, FLAGGED: 0, GONE: 0, "failed": 0}
    for order_id in sorted(ids):
        try:
            counts[_expire_one(order_id, now)] += 1
        except Exception:
            logger.exception("order expiry failed for order id %s", order_id)
            counts["failed"] += 1
            try:
                flag_review(order_id, "expiry_failed")
            except Exception:
                logger.exception("could not flag order id %s", order_id)
    return (
        f"expired {counts[DONE]}, skipped {counts[SKIPPED]}, flagged {counts[FLAGGED]}, "
        f"failed {counts['failed']}"
    )
