from datetime import timedelta

import pytest
from django.conf import settings
from django.utils import timezone

from apps.content.models import ContactMessage
from apps.content.services.contact import submit_contact_message
from apps.content.tasks import purge_contact_messages
from apps.core import tick_registry
from apps.notify.models import NotificationOutbox

pytestmark = pytest.mark.django_db


def _age(row: ContactMessage, days: int) -> None:
    when = timezone.now() - timedelta(days=days)
    ContactMessage.objects.filter(pk=row.pk).update(created_at=when)
    NotificationOutbox.objects.filter(dedupe_key=f"contact:{row.pk}").update(created_at=when)


def test_purge_deletes_old_rows_and_their_outbox(shop_email, valid_data):
    old = submit_contact_message(**valid_data)
    new = submit_contact_message(**valid_data)
    NotificationOutbox.objects.create(
        channel="email", to_address="x@example.test", template="generic", next_try_at=timezone.now()
    )
    NotificationOutbox.objects.filter(template="generic").update(
        created_at=timezone.now() - timedelta(days=9999)
    )
    _age(old, settings.CONTACT_RETENTION_DAYS + 1)
    _age(new, settings.CONTACT_RETENTION_DAYS - 1)
    purge_contact_messages()
    assert list(ContactMessage.objects.values_list("pk", flat=True)) == [new.pk]
    keys = set(NotificationOutbox.objects.values_list("dedupe_key", flat=True))
    assert f"contact:{old.pk}" not in keys
    assert f"contact:{new.pk}" in keys
    assert NotificationOutbox.objects.filter(template="generic").exists()


def test_task_is_registered():
    assert tick_registry.get_task("content.purge_contact_messages") is not None
