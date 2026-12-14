"""Housekeeping jobs of the orders app (registered in `OrdersConfig.ready()`)."""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from ..models import Order

KEEP = timedelta(days=90)
# status -> the timestamp column that says when the order reached it
FINAL_STAMPS = {
    "delivered": "delivered_at",
    "cancelled": "cancelled_at",
    "expired": "expired_at",
    "rejected": "rejected_at",
    "delivery_refused": "refused_at",
}


def blank_hashes() -> str:
    """V20: 90 days after a final status, forget which IP key and session an order came from."""
    cutoff = timezone.now() - KEEP
    final = Q()
    for status, stamp in FINAL_STAMPS.items():
        final |= Q(status=status, **{f"{stamp}__lt": cutoff})
    count = (
        Order.objects.filter(final)
        .exclude(placed_ip_key="", placed_session_hash="")
        .update(placed_ip_key="", placed_session_hash="")
    )
    return f"blanked {count}"
