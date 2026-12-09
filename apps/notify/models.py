from django.conf import settings
from django.db import models


class Channel(models.TextChoices):
    EMAIL = "email", "Email"
    TELEGRAM = "telegram", "Telegram"


class Status(models.TextChoices):
    PENDING = "pending", "Pending"
    SENDING = "sending", "Sending"
    SENT = "sent", "Sent"
    FAILED = "failed", "Failed"


class NotificationOutbox(models.Model):
    """Written in the caller's transaction, sent later by the tick (outbox pattern)."""

    channel = models.CharField(max_length=10, choices=Channel.choices)
    to_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    to_address = models.CharField(max_length=254)  # email address, or Telegram chat id
    template = models.CharField(max_length=64)
    context = models.JSONField(default=dict, blank=True)
    language = models.CharField(max_length=2, default="it")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    dedupe_key = models.CharField(max_length=128, null=True, blank=True, unique=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_try_at = models.DateTimeField()
    locked_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True)  # exception class only
    fallback_of = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="fallbacks"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["status", "next_try_at"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(channel__in=["email", "telegram"]),
                name="notify_outbox_channel_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["pending", "sending", "sent", "failed"]),
                name="notify_outbox_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"outbox#{self.pk}"


class TelegramLink(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="telegram_link"
    )
    chat_id = models.BigIntegerField(null=True, blank=True, unique=True)
    link_code_hash = models.CharField(max_length=64, blank=True, db_index=True)
    link_code_expires_at = models.DateTimeField(null=True, blank=True)
    linked_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=False)

    def __str__(self) -> str:
        return f"telegram-link#{self.pk}"


class TelegramPollState(models.Model):
    """Single row: the next getUpdates offset (so no update is read twice)."""

    next_offset = models.BigIntegerField(default=0)

    def __str__(self) -> str:
        return f"telegram-poll-state#{self.pk}"
