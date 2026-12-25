"""PayPal attempts, refunds, webhook events and checks (plan-006). Data and DB constraints only:
rows are changed by services (gate, attempts, refunds, webhooks, reconcile). Ledger rows stay in
`orders.Payment` (D0004); nothing here writes them."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

MAX_MONEY = 10**8  # exclusive: numeric(10, 2)


def _money() -> models.DecimalField:
    return models.DecimalField(max_digits=10, decimal_places=2)


def _user_fk() -> models.ForeignKey:
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )


class AttemptPurpose(models.TextChoices):
    FULL = "full"
    DEPOSIT = "deposit"
    BALANCE = "balance"


class AttemptStatus(models.TextChoices):
    CREATED = "created"
    CAPTURING = "capturing"
    PENDING = "pending"
    CAPTURED = "captured"
    DECLINED = "declined"
    VOIDED = "voided"
    EXPIRED = "expired"
    FAILED = "failed"
    NEEDS_OWNER = "needs_owner"


OPEN_ATTEMPT_STATUSES = (
    AttemptStatus.CREATED,
    AttemptStatus.CAPTURING,
    AttemptStatus.PENDING,
)


class PaymentAttempt(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True)  # PayPal custom_id
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="attempts")
    purpose = models.CharField(max_length=7, choices=AttemptPurpose.choices)
    amount = _money()
    currency = models.CharField(max_length=3, default="EUR")
    seq = models.PositiveIntegerField()  # per order
    invoice_id = models.CharField(max_length=40, unique=True)  # "<order number>-<seq>"
    paypal_order_id = models.CharField(max_length=40, unique=True, null=True, blank=True)
    paypal_capture_id = models.CharField(max_length=40, null=True, blank=True)  # noqa: DJ001
    status = models.CharField(
        max_length=11, choices=AttemptStatus.choices, default=AttemptStatus.CREATED
    )
    status_reason = models.CharField(max_length=100, blank=True)
    capture_try = models.PositiveIntegerField(default=0)
    capture_request_id = models.UUIDField(null=True, blank=True)
    last_paypal_status = models.CharField(max_length=30, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    check_count = models.PositiveIntegerField(default=0)
    final_check_at = models.DateTimeField(null=True, blank=True)
    created_by = _user_fk()
    session_hash = models.CharField(max_length=64, blank=True)
    via_pay_token = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    capture_started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    payment = models.OneToOneField(
        "orders.Payment",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payment_attempt",
    )

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index("status", "created_at", name="pay_attempt_status_created"),
            models.Index("order", "seq", name="pay_attempt_order_seq"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(currency="EUR"), name="pay_attempt_eur"),
            models.CheckConstraint(
                condition=Q(amount__gt=0, amount__lt=MAX_MONEY), name="pay_attempt_amount"
            ),
            models.CheckConstraint(
                condition=Q(purpose__in=AttemptPurpose.values), name="pay_attempt_purpose_valid"
            ),
            models.CheckConstraint(
                condition=Q(status__in=AttemptStatus.values), name="pay_attempt_status_valid"
            ),
            models.CheckConstraint(
                condition=~Q(status="captured") | Q(payment__isnull=False),
                name="pay_attempt_captured_has_payment",
            ),
            models.UniqueConstraint("order", "seq", name="pay_attempt_order_seq_unique"),
            models.UniqueConstraint(
                "order",
                condition=Q(status__in=OPEN_ATTEMPT_STATUSES),
                name="pay_attempt_one_open",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.invoice_id} {self.status}"


class RefundReason(models.TextChoices):
    RETURN = "return"
    CANCEL = "cancel"
    REFUSED = "refused"
    LATE = "late"
    CORRECTION = "correction"
    DASHBOARD = "dashboard"


class RefundStatus(models.TextChoices):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    UNKNOWN = "unknown"


class RefundAttempt(models.Model):
    request_id = models.UUIDField(default=uuid.uuid4, unique=True)  # PayPal request id + custom_id
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="refund_attempts"
    )
    capture = models.ForeignKey(
        "orders.Payment", on_delete=models.PROTECT, related_name="refund_attempts"
    )
    amount = _money()
    reason = models.CharField(max_length=10, choices=RefundReason.choices)
    # plan-012: the return part this refund pays; set exactly when the reason is `return`
    return_part = models.ForeignKey(
        "orders.ReturnRefund",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="refund_attempts",
    )
    status = models.CharField(
        max_length=9, choices=RefundStatus.choices, default=RefundStatus.PENDING
    )
    paypal_refund_id = models.CharField(max_length=40, unique=True, null=True, blank=True)
    error_text = models.CharField(max_length=300, blank=True)
    initiated_by = _user_fk()  # null only for a dashboard refund
    created_at = models.DateTimeField(default=timezone.now)
    first_call_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    payment = models.OneToOneField(
        "orders.Payment",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="refund_attempt",
    )
    credit = models.OneToOneField(
        "orders.OrderCredit",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="refund_attempt",
    )

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index("status", "created_at", name="pay_refund_status_created"),
            models.Index("order", name="pay_refund_order"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0, amount__lt=MAX_MONEY), name="pay_refund_amount"
            ),
            models.CheckConstraint(
                condition=Q(reason__in=RefundReason.values), name="pay_refund_reason_valid"
            ),
            models.CheckConstraint(
                condition=Q(status__in=RefundStatus.values), name="pay_refund_status_valid"
            ),
            models.CheckConstraint(
                condition=~Q(status="completed") | Q(payment__isnull=False),
                name="pay_refund_completed_has_payment",
            ),
            models.CheckConstraint(
                condition=Q(reason="return", return_part__isnull=False)
                | (~Q(reason="return") & Q(return_part__isnull=True)),
                name="pay_refund_return_part",
            ),
            # One live attempt per part. `completed` is NOT here: the gate books a COMPLETED
            # refund even on a released attempt, so that row must still be writable.
            models.UniqueConstraint(
                "return_part",
                condition=Q(status__in=["pending", "unknown"]),
                name="pay_refund_one_live_per_part",
            ),
        ]

    def __str__(self) -> str:
        return f"refund {self.request_id} {self.status}"


class WebhookStatus(models.TextChoices):
    RECEIVED = "received"
    OK = "ok"
    IGNORED = "ignored"
    ERROR = "error"
    FAILED = "failed"


class PayPalWebhookEvent(models.Model):
    event_id = models.CharField(max_length=60, unique=True)
    event_type = models.CharField(max_length=80)
    resource_type = models.CharField(max_length=40, blank=True)
    resource_id = models.CharField(max_length=60, blank=True)
    raw_body = models.BinaryField(null=True, blank=True)  # blanked after 90 days (S20)
    headers = models.JSONField(null=True, blank=True)  # blanked after 90 days (S20)
    status = models.CharField(
        max_length=8, choices=WebhookStatus.choices, default=WebhookStatus.RECEIVED
    )
    tries = models.PositiveIntegerField(default=0)
    next_try_at = models.DateTimeField(default=timezone.now)
    received_at = models.DateTimeField(default=timezone.now)
    processed_at = models.DateTimeField(null=True, blank=True)
    error_text = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index("status", "next_try_at", name="pay_webhook_status_next"),
            models.Index("received_at", name="pay_webhook_received"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=WebhookStatus.values), name="pay_webhook_status_valid"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event_type} {self.event_id}"


class PayPalCheck(models.Model):
    """A `paypal_check` run: `go_live_gaps()` accepts it only if it matches the current settings."""

    mode = models.CharField(max_length=7)
    client_id_hash = models.CharField(max_length=64)
    webhook_id = models.CharField(max_length=60, blank=True)
    merchant_id_hash = models.CharField(max_length=64, blank=True, default="")
    ok = models.BooleanField(default=False)
    detail = models.CharField(max_length=300, blank=True)
    checked_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-checked_at", "-id"]

    def __str__(self) -> str:
        return f"{self.mode} {'ok' if self.ok else 'failed'} {self.checked_at:%Y-%m-%d %H:%M}"
