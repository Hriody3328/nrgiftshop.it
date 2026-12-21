import logging
import threading
from datetime import timedelta
from pathlib import Path
from unittest import mock

import pytest
from django.conf import settings
from django.db import connection, transaction
from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import timezone

from apps.notify import services
from apps.notify.models import (
    Channel,
    NotificationOutbox,
    Status,
    TelegramLink,
    TelegramPollState,
)
from integrations.mail.fake import FakeMailClient
from integrations.telegram.fake import FakeTelegramClient, SentMessage
from integrations.telegram.protocol import Update


def _email(address="x@example.it", **kw):
    return services.notify(template="generic", to_address=address, context=_ctx(), **kw)


def _ctx():
    return {"title": "Hello", "message": "Body"}


# T09
@pytest.mark.django_db(transaction=True)
def test_notify_in_rolled_back_transaction_sends_nothing():
    with pytest.raises(RuntimeError), transaction.atomic():
        _email()
        raise RuntimeError("rollback")
    assert NotificationOutbox.objects.count() == 0
    assert services.send_outbox() == 0
    assert FakeMailClient.sent == []


@pytest.mark.django_db
def test_notify_writes_in_caller_transaction_and_sender_sends():
    row = _email()
    assert row.status == Status.PENDING
    assert FakeMailClient.sent == []  # nothing sent by notify() itself
    assert services.send_outbox() == 1
    row.refresh_from_db()
    assert row.status == Status.SENT and row.sent_at is not None
    assert FakeMailClient.sent[0].to == "x@example.it"


# T10
@pytest.mark.django_db
def test_dedupe_key_blocks_duplicate():
    first = _email(dedupe_key="order-1-paid")
    again = _email(dedupe_key="order-1-paid")
    assert again.pk == first.pk
    assert NotificationOutbox.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_senders_never_send_same_row():
    for i in range(12):
        _email(f"user{i}@example.it")
    barrier = threading.Barrier(2)

    def worker():
        try:
            barrier.wait()
            while services.send_outbox(limit=3):
                pass
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    sent_to = [m.to for m in FakeMailClient.sent]
    assert len(sent_to) == 12
    assert len(set(sent_to)) == 12
    assert NotificationOutbox.objects.filter(status=Status.SENT).count() == 12


@pytest.mark.django_db(transaction=True)
def test_skip_locked_ignores_rows_locked_by_another_transaction():
    rows = [_email(f"u{i}@example.it") for i in range(4)]
    claimed: list[int] = []

    def other():
        try:
            claimed.extend(r.pk for r in services.claim_batch(limit=10))
        finally:
            connection.close()

    with transaction.atomic():
        locked = list(
            NotificationOutbox.objects.select_for_update().filter(pk__in=[rows[0].pk, rows[1].pk])
        )
        assert len(locked) == 2
        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
    assert sorted(claimed) == sorted([rows[2].pk, rows[3].pk])


@pytest.mark.django_db
def test_stale_sending_row_is_reclaimed():
    row = _email()
    NotificationOutbox.objects.filter(pk=row.pk).update(
        status=Status.SENDING, locked_at=timezone.now() - timedelta(hours=1)
    )
    assert [r.pk for r in services.claim_batch()] == [row.pk]


# T11
@pytest.mark.django_db
@override_settings(OUTBOX_MAX_ATTEMPTS=2)
def test_telegram_failure_retries_then_one_email_fallback(linked_user):
    row = services.notify(
        template="generic", channel=Channel.TELEGRAM, user=linked_user, context=_ctx()
    )
    assert row.channel == Channel.TELEGRAM and row.to_address == "4242"
    FakeTelegramClient.fail = True

    assert services.send_outbox() == 0
    row.refresh_from_db()
    assert row.status == Status.PENDING and row.attempts == 1
    assert row.next_try_at > timezone.now()  # backoff
    assert services.send_outbox() == 0  # not due yet: no attempt
    row.refresh_from_db()
    assert row.attempts == 1

    NotificationOutbox.objects.filter(pk=row.pk).update(next_try_at=timezone.now())
    services.send_outbox()
    row.refresh_from_db()
    assert row.status == Status.FAILED and row.attempts == 2

    fallbacks = NotificationOutbox.objects.filter(fallback_of=row)
    assert fallbacks.count() == 1
    assert fallbacks[0].channel == Channel.EMAIL and fallbacks[0].to_address == linked_user.email

    # retries stopped: further runs neither touch the failed row nor add fallbacks
    services.send_outbox()
    row.refresh_from_db()
    assert row.attempts == 2
    assert NotificationOutbox.objects.filter(fallback_of=row).count() == 1
    assert [m.to for m in FakeMailClient.sent] == [linked_user.email]


@pytest.mark.django_db
@override_settings(OUTBOX_MAX_ATTEMPTS=1, OWNER_ALERT_EMAIL="owner@example.test")
def test_fallback_without_user_goes_to_owner_address():
    NotificationOutbox.objects.create(
        channel=Channel.TELEGRAM,
        to_address="999",
        template="generic",
        context=_ctx(),
        next_try_at=timezone.now(),
    )
    FakeTelegramClient.fail = True
    services.send_outbox()
    services.send_outbox()
    assert [m.to for m in FakeMailClient.sent] == ["owner@example.test"]


@pytest.mark.django_db
def test_telegram_without_link_falls_back_to_email_directly(make_user):
    user = make_user("nolink@example.it", "staff")
    row = services.notify(template="generic", channel=Channel.TELEGRAM, user=user, context=_ctx())
    assert row.channel == Channel.EMAIL and row.to_address == user.email


@pytest.mark.django_db
def test_telegram_fallback_ignores_given_address_and_needs_user(make_user, settings):
    user = make_user("nolink2@example.it", "staff")
    row = services.notify(
        template="generic",
        channel=Channel.TELEGRAM,
        user=user,
        to_address="999999",  # a chat id must never become an email address
        context=_ctx(),
    )
    assert row.channel == Channel.EMAIL and row.to_address == user.email
    with pytest.raises(ValueError):
        services.notify(template="generic", channel=Channel.TELEGRAM, context=_ctx())


@pytest.mark.django_db
@override_settings(OUTBOX_MAX_ATTEMPTS=1)
def test_failed_and_fallback_are_atomic(linked_user):
    row = services.notify(
        template="generic", channel=Channel.TELEGRAM, user=linked_user, context=_ctx()
    )
    FakeTelegramClient.fail = True
    with (
        mock.patch.object(services, "_queue_email_fallback", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError),
    ):
        services.send_outbox()
    row.refresh_from_db()
    assert row.status != Status.FAILED  # rolled back together with the fallback
    assert not NotificationOutbox.objects.filter(channel=Channel.EMAIL).exists()


@pytest.mark.django_db
def test_failing_template_does_not_stop_batch():
    bad = services.notify(template="does_not_exist", to_address="a@example.it")
    good = _email("b@example.it")
    assert services.send_outbox() == 1
    bad.refresh_from_db()
    good.refresh_from_db()
    assert bad.last_error == "TemplateDoesNotExist" and good.status == Status.SENT


# T12
def _start(code, chat_id=777, update_id=1):
    return Update(update_id=update_id, chat_id=chat_id, text=f"/start {code}")


@pytest.mark.django_db
def test_link_happy_path_and_code_is_hashed(make_user):
    user = make_user("s@example.it", "staff")
    code = services.create_link_code(user)
    link = TelegramLink.objects.get(user=user)
    assert link.link_code_hash and code not in link.link_code_hash
    assert services.deep_link(code) == f"https://t.me/nr_test_bot?start={code}"

    FakeTelegramClient.incoming = [_start(code)]
    assert services.poll_telegram() == "updates=1 linked=1"
    link.refresh_from_db()
    assert link.chat_id == 777 and link.active and link.link_code_hash == ""
    assert NotificationOutbox.objects.filter(template="telegram_linked").count() == 1


@pytest.mark.django_db
def test_link_expired_and_reused_code_not_linked(make_user):
    user = make_user("s@example.it", "staff")
    code = services.create_link_code(user)
    TelegramLink.objects.filter(user=user).update(
        link_code_expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert services.complete_link(code, 1) is None

    code = services.create_link_code(user)
    assert services.complete_link(code, 1) is not None
    assert services.complete_link(code, 2) is None  # one-time
    assert TelegramLink.objects.get(user=user).chat_id == 1


@pytest.mark.django_db
def test_customer_cannot_link(make_user):
    customer = make_user("c@example.it", "customer")
    with pytest.raises(services.LinkNotAllowedError):
        services.create_link_code(customer)
    # even a forged link row for a customer is refused at completion
    TelegramLink.objects.create(
        user=customer,
        link_code_hash=services._hash_code("abc"),
        link_code_expires_at=timezone.now() + timedelta(minutes=5),
    )
    assert services.complete_link("abc", 5) is None


@pytest.mark.django_db
def test_unknown_chat_and_garbage_ignored_offset_advances(make_user):
    FakeTelegramClient.incoming = [
        Update(5, 111, "/start nonsense"),
        Update(6, 111, "hello"),
        Update(7, 0, ""),
    ]
    assert services.poll_telegram() == "updates=3 linked=0"
    assert TelegramLink.objects.count() == 0
    assert NotificationOutbox.objects.count() == 0
    services.poll_telegram()
    assert FakeTelegramClient.offsets == [None, 8]


@pytest.mark.django_db
def test_poll_survives_bad_update_and_advances_offset(make_user):
    user = make_user("s@example.it", "staff")
    code = services.create_link_code(user)
    FakeTelegramClient.incoming = [_start("boom", update_id=3), _start(code, update_id=4)]
    real = services.complete_link

    def flaky(c, chat_id):
        if c == "boom":
            raise RuntimeError("bad update")
        return real(c, chat_id)

    with mock.patch.object(services, "complete_link", side_effect=flaky):
        assert services.poll_telegram() == "updates=2 linked=1"
    assert TelegramPollState.objects.get(pk=1).next_offset == 5


@pytest.mark.django_db
def test_unlink(make_user):
    user = make_user("s@example.it", "staff")
    services.complete_link(services.create_link_code(user), 9)
    services.unlink(user)
    link = TelegramLink.objects.get(user=user)
    assert link.chat_id is None and not link.active


@pytest.fixture
def portal_base(settings):
    """Stand-in for the frontend's portal/base.html so the page renders in this test."""
    settings.TEMPLATES = [
        {
            **settings.TEMPLATES[0],
            "APP_DIRS": False,
            "OPTIONS": {
                **settings.TEMPLATES[0]["OPTIONS"],
                "loaders": [
                    "django.template.loaders.filesystem.Loader",
                    "django.template.loaders.app_directories.Loader",
                    (
                        "django.template.loaders.locmem.Loader",
                        {
                            "portal/base.html": "<title>{% block title %}{% endblock %}</title>"
                            "{% block content %}{% endblock %}"
                        },
                    ),
                ],
            },
        }
    ]


@pytest.mark.django_db
def test_link_view_roles_and_flow(client, make_user, portal_base):
    assert client.post("/portal/telegram/link/").status_code == 302  # anonymous -> login
    client.force_login(make_user("c@example.it", "customer"))
    assert client.post("/portal/telegram/link/").status_code == 403
    assert client.get("/portal/telegram/").status_code == 403

    user = make_user("s@example.it", "staff")
    client.force_login(user)
    assert b"https://t.me/" not in client.get("/portal/telegram/link/").content
    response = client.post("/portal/telegram/link/")
    assert response.status_code == 200
    link = response.context["deep_link"]
    assert link.startswith("https://t.me/nr_test_bot?start=")
    assert link.encode() in response.content

    services.complete_link(link.split("start=")[1], 31)
    assert client.get("/portal/telegram/").status_code == 200  # menu target
    assert client.get("/portal/telegram/").context["linked"] is True
    assert client.get("/portal/telegram/link/").context["linked"] is True
    assert client.post("/portal/telegram/unlink/").status_code == 302
    assert TelegramLink.objects.get(user=user).active is False


# T13
TEMPLATES = Path(settings.BASE_DIR) / "templates" / "notify"


def test_telegram_templates_have_no_address_or_phone():
    files = sorted(TEMPLATES.glob("*/telegram.txt"))
    assert files
    ctx = {
        "title": "T",
        "message": "M",
        "address": "Via Roma 1, Milano",
        "shipping_address": "Via Roma 1",
        "phone": "+39 333 1234567",
        "customer_phone": "+39 333 1234567",
    }
    for path in files:
        source = path.read_text(encoding="utf-8").lower()
        for word in ("address", "phone", "indirizzo", "telefono"):
            assert word not in source, path
        rendered = render_to_string(f"notify/{path.parent.name}/telegram.txt", ctx)
        assert "Via Roma" not in rendered and "1234567" not in rendered


# T25
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("language", "footer"),
    [("it", "Messaggio automatico"), ("en", "Automatic message")],
)
def test_email_rendered_in_row_language_with_text_part(language, footer):
    services.notify(
        template="generic", to_address="x@example.it", context=_ctx(), language=language
    )
    services.send_outbox()
    mail = FakeMailClient.sent[0]
    assert mail.subject == "Hello"
    assert f'<html lang="{language}">' in mail.html and footer in mail.html
    assert footer in mail.text and "<" not in mail.text
    assert mail.text.strip()


# T28 (notify part)
@pytest.mark.django_db
def test_no_email_address_in_logs_during_notify(caplog, linked_user):
    caplog.set_level(logging.DEBUG)
    services.notify(template="generic", to_address="leaky.person@example.it", context=_ctx())
    services.notify(template="nope", to_address="leaky.person@example.it")
    services.notify(template="generic", channel=Channel.TELEGRAM, user=linked_user, context=_ctx())
    FakeTelegramClient.fail = True
    services.send_outbox()
    assert "leaky.person" not in caplog.text
    assert linked_user.email not in caplog.text
    assert FakeTelegramClient.sent == [] or isinstance(FakeTelegramClient.sent[0], SentMessage)


@pytest.mark.django_db
def test_notify_to_an_italian_language_staff_user_is_stored_in_english(make_user):
    for role in ("owner", "staff"):
        user = make_user(f"{role}@example.test", role)
        user.language = "it"
        user.save(update_fields=["language"])
        row = services.notify(template="generic", user=user, context=_ctx())
        assert row.language == "en", role


@pytest.mark.django_db
def test_notify_to_a_customer_keeps_their_language(make_user):
    customer = make_user("cust@example.test", "customer")
    customer.language = "it"
    customer.save(update_fields=["language"])
    assert services.notify(template="generic", user=customer, context=_ctx()).language == "it"
    customer.language = "en"
    customer.save(update_fields=["language"])
    assert services.notify(template="generic", user=customer, context=_ctx()).language == "en"


@pytest.mark.django_db
def test_notify_explicit_language_still_wins(make_user):
    owner = make_user("owner@example.test", "owner")
    row = services.notify(template="generic", user=owner, context=_ctx(), language="it")
    assert row.language == "it"
