"""Scheduled content jobs (registered in `ContentConfig.ready()`)."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core import tick_registry
from apps.notify.models import NotificationOutbox

from .models import ContactMessage

TEMPLATE = "contact_message"


def purge_contact_messages() -> str:
    """Delete contact messages (and their queued emails, which hold a copy) past retention."""
    cutoff = timezone.now() - timedelta(days=settings.CONTACT_RETENTION_DAYS)
    with transaction.atomic():
        outbox, _ = NotificationOutbox.objects.filter(
            template=TEMPLATE, created_at__lt=cutoff
        ).delete()
        rows, _ = ContactMessage.objects.filter(created_at__lt=cutoff).delete()
    return f"messages={rows} outbox={outbox}"


def register_tasks() -> None:
    tick_registry.register(
        "content.purge_contact_messages",
        purge_contact_messages,
        every=timedelta(days=1),
        max_age=timedelta(days=3),
        timeout=timedelta(minutes=2),
    )
