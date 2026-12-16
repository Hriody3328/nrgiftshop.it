"""Fix round 1 / M2: erasing a customer also removes the outbox copies of their contact
messages (the queued shop alert holds the name, email, phone and text)."""

import pytest

from apps.accounts.privacy import Subject
from apps.content.models import ContactMessage
from apps.content.privacy import ContentSection
from apps.content.services.contact import submit_contact_message
from apps.notify.models import NotificationOutbox
from apps.shop.models import ShopSettings

pytestmark = pytest.mark.django_db


def _subject(*emails: str) -> Subject:
    return Subject(user_id=1, emails=frozenset(emails))


def test_shop_alert_copy_is_deleted_with_the_message(shop_email, valid_data):
    mine = submit_contact_message(**valid_data)
    other = submit_contact_message(**{**valid_data, "email": "other@example.test"})
    counts = ContentSection().erase(_subject("mario@example.test"))
    assert counts == {"contact_messages": 1, "contact_outbox_rows": 1}
    assert not ContactMessage.objects.filter(pk=mine.pk).exists()
    assert list(NotificationOutbox.objects.values_list("dedupe_key", flat=True)) == [
        f"contact:{other.pk}"
    ]


def test_per_owner_copies_are_deleted_too(make_user, valid_data):
    ShopSettings.objects.filter(pk=1).update(email="")
    make_user("a@example.test", "owner")
    make_user("b@example.test", "owner")
    row = submit_contact_message(**valid_data)
    assert (
        NotificationOutbox.objects.filter(dedupe_key__startswith=f"contact:{row.pk}:u").count() == 2
    )
    ContentSection().erase(_subject("mario@example.test"))
    assert not NotificationOutbox.objects.filter(template="contact_message").exists()


def test_a_message_id_that_is_a_prefix_of_another_is_not_matched(shop_email, valid_data):
    """`contact:1` must not catch `contact:10`."""
    mine = submit_contact_message(**valid_data)
    other = submit_contact_message(**{**valid_data, "email": "other@example.test"})
    NotificationOutbox.objects.filter(dedupe_key=f"contact:{other.pk}").update(
        dedupe_key=f"contact:{mine.pk}0"
    )
    ContentSection().erase(_subject("mario@example.test"))
    assert NotificationOutbox.objects.filter(dedupe_key=f"contact:{mine.pk}0").exists()


def test_nothing_to_erase_touches_no_outbox_row(shop_email, valid_data):
    submit_contact_message(**valid_data)
    counts = ContentSection().erase(_subject("nobody@example.test"))
    assert counts == {"contact_messages": 0, "contact_outbox_rows": 0}
    assert NotificationOutbox.objects.count() == 1
