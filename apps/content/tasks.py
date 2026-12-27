"""Scheduled content jobs (registered in `ContentConfig.ready()`)."""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.core import tick_registry
from apps.core.files import delete_files_on_commit
from apps.notify.models import NotificationOutbox

from .models import ContactMessage
from .page_models import Page, PageImage, PageVersion
from .services.pages import IMAGE_LOCK

logger = logging.getLogger(__name__)

TEMPLATE = "contact_message"
IMAGE_GRACE = timedelta(days=2)  # an upload not yet in a saved draft


def purge_contact_messages() -> str:
    """Delete contact messages (and their queued emails, which hold a copy) past retention."""
    cutoff = timezone.now() - timedelta(days=settings.CONTACT_RETENTION_DAYS)
    with transaction.atomic():
        outbox, _ = NotificationOutbox.objects.filter(
            template=TEMPLATE, created_at__lt=cutoff
        ).delete()
        rows, _ = ContactMessage.objects.filter(created_at__lt=cutoff).delete()
    return f"messages={rows} outbox={outbox}"


def _used_image_ids() -> set[int]:
    """Every image a draft or a version refers to, in its body or as the lead picture."""
    used: set[int] = set()
    for model, field in ((Page, "draft_image_ids"), (PageVersion, "image_ids")):
        for ids, lead_id in model.objects.values_list(field, "lead_image_id").iterator():
            used.update(ids)
            if lead_id is not None:
                used.add(lead_id)
    return used


def purge_page_images() -> str:
    """Delete the page images older than 2 days that nothing uses; their files go on commit."""
    cutoff = timezone.now() - IMAGE_GRACE
    deleted = failed = 0
    with transaction.atomic():
        with connection.cursor() as cur:  # save / restore / publish wait, so none is mid-way
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [IMAGE_LOCK])
        used = _used_image_ids()
        for image in PageImage.objects.filter(created_at__lt=cutoff).order_by("pk"):
            if image.pk in used:
                continue
            pk = image.pk
            try:
                with transaction.atomic():  # one bad row must not stop the others
                    delete_files_on_commit([image.file])
                    image.delete()
                deleted += 1
            except Exception:
                logger.exception("Could not delete page image %s", pk)
                failed += 1
    return f"images={deleted} failed={failed}"


def register_tasks() -> None:
    tick_registry.register(
        "content.purge_contact_messages",
        purge_contact_messages,
        every=timedelta(days=1),
        max_age=timedelta(days=3),
        timeout=timedelta(minutes=2),
    )
    tick_registry.register(
        "content.purge_page_images",
        purge_page_images,
        every=timedelta(days=1),
        max_age=timedelta(days=3),
        timeout=timedelta(minutes=2),
    )
