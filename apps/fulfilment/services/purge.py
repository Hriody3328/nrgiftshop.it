"""Retention: label PDFs and webhook bodies. Both return counts for the tick log (no PII)."""

import logging
from datetime import timedelta

from django.core.files.storage import storages
from django.db.models import Q
from django.utils import timezone

from apps.orders.models import Order
from apps.orders.tokens import FINAL_STATUSES

from ..models import SendcloudWebhookEvent, Shipment, ShipmentStatus

logger = logging.getLogger("apps.fulfilment")

LABEL_KEEP_DAYS = 30
BODY_KEEP_DAYS = 90
BATCH = 200


def retention_over_q(prefix: str = "") -> Q:
    """Orders whose label must no longer be kept or shown: shipped 30+ days ago, or final.
    `prefix` is the path to the order ("order__" from a Shipment). The one rule shared by the
    purge and `label_retention_over`."""
    cutoff = timezone.now() - timedelta(days=LABEL_KEEP_DAYS)
    return Q(**{f"{prefix}shipped_at__lte": cutoff}) | Q(**{f"{prefix}status__in": FINAL_STATUSES})


def label_retention_over(order_id: int) -> bool:
    """True when the label of this order is past its retention (same rule as the purge)."""
    return Order.objects.filter(retention_over_q(), pk=order_id).exists()


def delete_label_file(shipment: Shipment, *, strict: bool = False) -> bool:
    """Remove the stored PDF and clear the column (a missing file is fine). With `strict` a
    storage error is raised (erasure must report failure); otherwise it is logged and False."""
    name = shipment.label_file.name if shipment.label_file else ""
    if not name:
        return False
    try:
        storages["private"].delete(name)
    except OSError as exc:
        if strict:
            raise
        logger.warning("label file of shipment %s not deleted: %s", shipment.pk, type(exc).__name__)
        return False
    shipment.label_file = None
    shipment.save(update_fields=["label_file"])
    return True


def purge_label_files() -> int:
    """Delete label files 30 days after the order shipped, or once the order is final or the
    shipment voided, whichever is earlier."""
    due = (
        Shipment.objects.exclude(label_file="")
        .exclude(label_file__isnull=True)
        .filter(retention_over_q("order__") | Q(status=ShipmentStatus.VOIDED))
        .order_by("id")[:BATCH]
    )
    return sum(delete_label_file(s) for s in due)


def purge_webhook_bodies() -> int:
    """Blank `raw_body` of events older than 90 days (the row stays as the audit trail)."""
    cutoff = timezone.now() - timedelta(days=BODY_KEEP_DAYS)
    return SendcloudWebhookEvent.objects.filter(
        received_at__lt=cutoff, raw_body__isnull=False
    ).update(raw_body=None)
