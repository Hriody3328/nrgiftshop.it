import logging

import pytest

from apps.accounts import hooks, services
from apps.notify import services as notify_services
from apps.notify.models import NotificationOutbox, TelegramLink

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def isolated_account_hooks():
    saved = hooks.registered_hooks()
    yield
    hooks.restore_hooks(saved)


def test_notify_registered_its_unlink_hook_once():
    registered = hooks.registered_hooks()
    assert registered.count(notify_services.on_user_deactivated) == 1


def test_deactivating_removes_the_telegram_link(linked_user, make_user):
    owner = make_user("o@example.test", "owner")
    services.set_active(linked_user, False, actor=owner)
    link = TelegramLink.objects.get(user=linked_user)
    assert link.chat_id is None and link.active is False


def test_notify_to_inactive_user_creates_no_row(make_user, caplog):
    user = make_user("gone@example.test", "staff")
    user.is_active = False
    user.save(update_fields=["is_active"])
    with caplog.at_level(logging.INFO, logger="apps.notify.services"):
        result = notify_services.notify(template="generic", user=user, context={"title": "t"})
    assert result is None
    assert NotificationOutbox.objects.count() == 0
    assert any("inactive" in r.getMessage() for r in caplog.records)


def _row(user, status="pending", **kw):
    from django.utils import timezone

    return NotificationOutbox.objects.create(
        channel="email",
        to_user=user,
        to_address=user.email,
        template="generic",
        context={"title": "t"},
        status=status,
        next_try_at=timezone.now(),
        **kw,
    )


def test_deactivating_cancels_pending_and_sending_rows(make_user):
    owner = make_user("o@example.test", "owner")
    user = make_user("s@example.test", "staff")
    other = make_user("other@example.test", "staff")
    pending, sending, sent = _row(user), _row(user, "sending"), _row(user, "sent")
    keep = _row(other)
    services.set_active(user, False, actor=owner)
    for row in (pending, sending):
        row.refresh_from_db()
        assert row.status == "failed" and row.last_error == "UserDeactivated"
    sent.refresh_from_db()
    keep.refresh_from_db()
    assert sent.status == "sent" and keep.status == "pending"


def test_send_one_skips_a_claimed_row_of_an_inactive_user(make_user):
    from integrations.mail.fake import FakeMailClient

    user = make_user("s@example.test", "staff")
    row = _row(user, "sending")
    type(user).objects.filter(pk=user.pk).update(is_active=False)
    assert notify_services.send_one(row) is False
    row.refresh_from_db()
    assert row.status == "failed" and row.last_error == "UserDeactivated"
    assert FakeMailClient.sent == []


def test_email_fallback_is_not_queued_for_an_inactive_user(make_user):
    user = make_user("s@example.test", "staff")
    row = _row(user, "failed")
    type(user).objects.filter(pk=user.pk).update(is_active=False)
    notify_services._queue_email_fallback(row)
    assert not NotificationOutbox.objects.filter(fallback_of=row).exists()


def test_manual_unlink_keeps_queued_messages(linked_user):
    row = _row(linked_user)
    notify_services.unlink(linked_user)
    row.refresh_from_db()
    assert row.status == "pending"
