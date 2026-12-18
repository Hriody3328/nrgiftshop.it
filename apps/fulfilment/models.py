import uuid

from django.conf import settings
from django.core.files.storage import Storage, storages
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


def private_storage() -> Storage:
    return storages["private"]


class ShipmentSource(models.TextChoices):
    MANUAL = "manual"
    SENDCLOUD = "sendcloud"


class ShipmentStatus(models.TextChoices):
    LABEL_PENDING = "label_pending"
    LABEL_CREATED = "label_created"
    IN_TRANSIT = "in_transit"
    DELIVERED_BY_CARRIER = "delivered_by_carrier"
    PROBLEM = "problem"
    VOIDED = "voided"


TRACKING_REGEX = r"^[A-Z0-9-]{4,40}$"


class Shipment(models.Model):
    """One parcel of one order. At most one is live (not voided); a replaced one stays as voided.
    Written only by `apps.fulfilment.services`. Sendcloud columns stay empty until Build B."""

    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="shipments")
    source = models.CharField(max_length=10, choices=ShipmentSource.choices)
    status = models.CharField(max_length=20, choices=ShipmentStatus.choices)
    external_ref = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    carrier_code = models.CharField(max_length=20, blank=True)
    carrier_name = models.CharField(max_length=60, blank=True)
    tracking_number = models.CharField(max_length=40, blank=True)
    tracking_url = models.CharField(max_length=300, blank=True)
    sendcloud_parcel_id = models.BigIntegerField(null=True, blank=True, unique=True)
    sendcloud_shipment_id = models.CharField(max_length=64, blank=True, default="")
    label_file = models.FileField(storage=private_storage, null=True, blank=True)
    weight_g = models.PositiveIntegerField(null=True, blank=True)
    carrier_status_code = models.CharField(max_length=20, blank=True)
    carrier_status_text = models.CharField(max_length=120, blank=True)
    carrier_status_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    void_reason = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order"], condition=~Q(status="voided"), name="ful_one_live"
            ),
            models.CheckConstraint(
                condition=~Q(source="manual")
                | (Q(sendcloud_parcel_id__isnull=True) & ~Q(tracking_number="")),
                name="ful_manual_shape",
            ),
            models.CheckConstraint(
                condition=~Q(source="sendcloud")
                | Q(status__in=["label_pending", "voided"])
                | Q(sendcloud_parcel_id__isnull=False),
                name="ful_sendcloud_shape",
            ),
            models.CheckConstraint(
                condition=(Q(status="voided") & Q(voided_at__isnull=False))
                | (~Q(status="voided") & Q(voided_at__isnull=True)),
                name="ful_voided",
            ),
            models.CheckConstraint(
                condition=Q(tracking_number="") | Q(tracking_number__regex=TRACKING_REGEX),
                name="ful_tracking_format",
            ),
            models.CheckConstraint(
                condition=Q(tracking_url="") | Q(tracking_url__startswith="https://"),
                name="ful_tracking_url_https",
            ),
        ]
        indexes = [
            models.Index(
                F("status"),
                F("carrier_status_at").desc(),
                name="ful_carrier_delivered",
                condition=Q(status="delivered_by_carrier"),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.order_id} {self.carrier_code} {self.tracking_number}"


class WebhookResult(models.TextChoices):
    OK = "ok"
    IGNORED = "ignored"
    UNKNOWN_PARCEL = "unknown_parcel"
    STALE = "stale"
    ERROR = "error"


class SendcloudWebhookEvent(models.Model):
    """One Sendcloud `parcel_status_changed` delivery with a valid signature. `event_key` is the
    sha256 of the raw body, so a retry is a duplicate. `raw_body` is blanked after 90 days (it is
    the only column that can hold personal data). Written only by `services.webhooks`."""

    event_key = models.CharField(max_length=64, unique=True)
    action = models.CharField(max_length=60, blank=True)
    parcel_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    status_code = models.CharField(max_length=20, blank=True)
    event_at = models.DateTimeField(null=True, blank=True)
    raw_body = models.BinaryField(null=True, blank=True)
    received_at = models.DateTimeField(default=timezone.now)
    processed_at = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=20, choices=WebhookResult.choices, blank=True)
    error_text = models.CharField(max_length=200, blank=True)

    def __str__(self) -> str:
        return f"{self.action} {self.parcel_id} {self.result}"
