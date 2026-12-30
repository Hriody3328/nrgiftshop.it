import json
import os
from datetime import timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from unittest import mock

import pytest
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management import call_command
from django.db import connections
from django.test import override_settings
from django.utils import timezone

from apps.core import services, tick_registry
from apps.core.models import JobRun, WatchdogIncident
from apps.core.money import quantize_money
from apps.core.uploads import validate_image_upload
from integrations.mail.fake import FakeMailClient
from integrations.telegram.fake import FakeTelegramClient

EVERY, MAX_AGE, TIMEOUT = timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=1)


def _register(name, func=lambda: "done", **kw):
    tick_registry.register(
        name,
        func,
        every=kw.get("every", EVERY),
        max_age=kw.get("max_age", MAX_AGE),
        timeout=TIMEOUT,
    )


def _ok_run(task, ago=timedelta(seconds=10), ok=True):
    start = timezone.now() - ago
    return JobRun.objects.create(task=task, started_at=start, finished_at=start, ok=ok)


# T14
@pytest.mark.django_db
def test_tick_runs_tasks_and_failure_does_not_stop_others():
    calls = []

    def boom():
        raise RuntimeError("secret@example.it exploded")

    _register("a", lambda: calls.append("a") or "A")
    _register("b", boom)
    _register("c", lambda: calls.append("c"))
    out = StringIO()
    call_command("shop_tick", stdout=out)
    assert calls == ["a", "c"]
    runs = {r.task: r for r in JobRun.objects.all()}
    assert set(runs) == {"a", "b", "c"}
    assert JobRun.objects.count() == 3
    assert runs["a"].ok and runs["a"].detail == "A"
    assert not runs["b"].ok and runs["b"].detail == "RuntimeError"
    assert "secret@example.it" not in runs["b"].detail


@pytest.mark.django_db
def test_task_not_due_is_skipped():
    calls = []
    _register("a", lambda: calls.append(1))
    call_command("shop_tick", stdout=StringIO())
    call_command("shop_tick", stdout=StringIO())  # last run is < 1 min old
    assert calls == [1]
    assert JobRun.objects.count() == 1


# T15
@pytest.mark.django_db
def test_tick_exits_when_lock_held_by_another_connection():
    calls = []
    _register("a", lambda: calls.append(1))
    other = connections["default"].copy()
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", [settings.TICK_LOCK_ID])
            assert cursor.fetchone()[0] is True
        out = StringIO()
        call_command("shop_tick", stdout=out)
        assert calls == []
        assert JobRun.objects.count() == 0
        assert "lock" in out.getvalue()
    finally:
        # Unlock before closing: a closed session releases its locks only when its server
        # process ends, a moment later, and under load the tick below could still find it held.
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [settings.TICK_LOCK_ID])
        other.close()
    # lock released by the other session: the tick runs again
    call_command("shop_tick", stdout=StringIO())
    assert calls == [1]


# T16
@pytest.mark.django_db
def test_watchdog_alerts_once_via_adapters_then_recovered():
    _register("slow", max_age=timedelta(minutes=5))
    tick_registry.set_owner_chat_provider(lambda: ["555"])
    outbox = apps.get_model("notify", "NotificationOutbox")

    call_command("watchdog", stdout=StringIO())
    assert len(FakeMailClient.sent) == 1
    assert [m.chat_id for m in FakeTelegramClient.sent] == ["555"]
    assert "slow" in FakeMailClient.sent[0].subject
    assert WatchdogIncident.objects.filter(task="slow", closed_at__isnull=True).count() == 1

    call_command("watchdog", stdout=StringIO())  # still stale: no second alert
    assert len(FakeMailClient.sent) == 1
    assert len(FakeTelegramClient.sent) == 1

    _ok_run("slow")  # task healthy again
    call_command("watchdog", stdout=StringIO())
    assert len(FakeMailClient.sent) == 2
    assert "Recovered" in FakeMailClient.sent[1].subject
    assert WatchdogIncident.objects.get(task="slow").closed_at is not None

    call_command("watchdog", stdout=StringIO())  # nothing more
    assert len(FakeMailClient.sent) == 2
    assert outbox.objects.count() == 0  # never through the outbox


@pytest.mark.django_db
def test_watchdog_retries_alert_when_all_channels_failed():
    _register("slow")
    FakeMailClient.fail = True
    call_command("watchdog", stdout=StringIO())
    incident = WatchdogIncident.objects.get(task="slow")
    assert incident.alerted_at is None
    FakeMailClient.fail = False
    call_command("watchdog", stdout=StringIO())
    incident.refresh_from_db()
    assert incident.alerted_at is not None
    assert len(FakeMailClient.sent) == 1


@pytest.mark.django_db
def test_watchdog_stale_when_ok_run_too_old():
    _register("t")
    _ok_run("t", ago=timedelta(minutes=30))
    _ok_run("t", ago=timedelta(seconds=5), ok=False)  # a failed run does not count
    assert services.selectors.stale_tasks() == ["t"]


# T17
@pytest.mark.django_db
def test_healthz_200_when_fresh(client):
    _register("t")
    _ok_run("t")
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_healthz_503_when_stale_and_no_secrets(client, settings):
    _register("t")
    response = client.get("/healthz")
    assert response.status_code == 503
    body = response.json()
    assert body == {"status": "fail"}  # no task names for the public
    text = json.dumps(body)
    for secret in (settings.SECRET_KEY, settings.IP_HASH_SALT, "version", "t"):
        assert secret not in text.replace("status", "").replace("fail", "")


@pytest.mark.django_db
def test_healthz_503_when_db_down(client):
    from django.db import OperationalError

    with mock.patch("apps.core.views.health.connection") as conn:
        conn.cursor.side_effect = OperationalError("down")
        response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "fail"}


@pytest.mark.django_db
def test_healthz_live_200_even_when_tasks_never_ran(client):
    _register("t")  # never ran: /healthz is 503 but liveness must be 200 (no start-up deadlock)
    assert client.get("/healthz").status_code == 503
    response = client.get("/healthz/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_healthz_live_503_when_db_down(client):
    from django.db import OperationalError

    with mock.patch("apps.core.views.health.connection") as conn:
        conn.cursor.side_effect = OperationalError("down")
        response = client.get("/healthz/live")
    assert response.status_code == 503
    assert response.json() == {"status": "fail"}


@pytest.mark.django_db
def test_stale_tasks_uses_one_query(django_assert_num_queries):
    for name in ("a", "b", "c"):
        _register(name)
        _ok_run(name)
    with django_assert_num_queries(1):
        assert services.selectors.stale_tasks() == []


@pytest.mark.django_db
def test_alert_sends_telegram_before_email_and_survives_crashes():
    order = []
    tick_registry.set_owner_chat_provider(lambda: ["555"])
    with (
        mock.patch.object(
            FakeTelegramClient, "send_message", side_effect=lambda *a, **k: order.append("tg")
        ),
        mock.patch.object(FakeMailClient, "send", side_effect=lambda *a, **k: order.append("mail")),
    ):
        assert services._alert("s", "t") is True
    assert order == ["tg", "mail"]

    with mock.patch.object(FakeMailClient, "send", side_effect=RuntimeError("smtp hang")):
        assert services._alert("s", "t") is True  # Telegram still delivered, no crash


# T32
@pytest.mark.django_db
def test_prune_jobruns_removes_only_old_rows():
    old = _ok_run("t", ago=timedelta(days=15))
    edge = _ok_run("t", ago=timedelta(days=13))
    new = _ok_run("t")
    assert services.prune_jobruns() == "deleted 1"
    assert set(JobRun.objects.values_list("pk", flat=True)) == {edge.pk, new.pk}
    assert old.pk not in JobRun.objects.values_list("pk", flat=True)


def test_prune_task_registered_by_core():
    assert apps.get_app_config("core").name == "apps.core"
    # the autouse fixture emptied the registry: re-run ready() to see the registration
    apps.get_app_config("core").ready()
    assert tick_registry.get_task("prune_jobruns") is not None


# T33
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0.005", "0.01"),
        ("0.004", "0.00"),
        ("2.675", "2.68"),
        ("1.005", "1.01"),
        (Decimal("10"), "10.00"),
        (3, "3.00"),
        ("-0.005", "-0.01"),
    ],
)
def test_money_rounds_half_up(value, expected):
    assert str(quantize_money(value)) == expected


def test_money_refuses_float():
    with pytest.raises(TypeError):
        quantize_money(1.005)


# T31
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>'


def test_upload_validator():
    assert validate_image_upload(BytesIO(PNG)) == "image/png"
    assert validate_image_upload(BytesIO(b"\xff\xd8\xff\xe0" + b"0" * 20)) == "image/jpeg"
    assert validate_image_upload(BytesIO(b"RIFF\0\0\0\0WEBPVP8 ")) == "image/webp"
    for bad in (SVG, b"<html>hi</html>", b"", b"GIF"):
        with pytest.raises(ValidationError):
            validate_image_upload(BytesIO(bad))
    with pytest.raises(ValidationError):
        validate_image_upload(BytesIO(PNG), max_bytes=10)


@pytest.fixture
def private_dir(tmp_path):
    with override_settings(
        STORAGES={
            **__import__("django.conf", fromlist=["settings"]).settings.STORAGES,
            "private": {
                "BACKEND": "config.storage.PrivateFileSystemStorage",
                "OPTIONS": {"location": str(tmp_path)},
            },
        }
    ):
        yield tmp_path


@pytest.mark.django_db
def test_private_media_permissions_and_headers(client, make_user, private_dir):
    storages["private"].save("labels/a.png", ContentFile(PNG))
    storages["private"].save("labels/evil.svg", ContentFile(SVG))
    url = "/portal/media/labels/a.png"

    assert client.get(url).status_code == 404  # anonymous
    client.force_login(make_user("c@example.it", "customer"))
    assert client.get(url).status_code == 404  # customer
    client.force_login(make_user("s@example.it", "staff"))
    response = client.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert b"".join(response.streaming_content) == PNG

    svg = client.get("/portal/media/labels/evil.svg")
    assert svg["Content-Type"] == "application/octet-stream"
    assert "attachment" in svg["Content-Disposition"]

    assert client.get("/portal/media/missing.png").status_code == 404
    assert client.get("/portal/media/..%2f..%2fsecret.txt").status_code == 404
    assert client.get("/portal/media/%2e%2e/%2e%2e/manage.py").status_code == 404
    assert os.path.exists(private_dir / "labels" / "a.png")


def test_log_filter_redacts_email_in_exception_text():
    import logging

    from config.logging_filters import EmailRedactFilter, sentry_before_send

    try:
        raise ValueError("cannot mail leaky.person@example.it")
    except ValueError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    assert EmailRedactFilter().filter(record)
    assert record.exc_info is None
    assert "leaky.person" not in (record.exc_text or "")
    assert "[email]" in (record.exc_text or "")
    assert "leaky.person" not in logging.Formatter().format(record)

    event = {
        "message": "to a@b.it",
        "exception": {"values": [{"type": "ValueError", "value": "bad a@b.it"}]},
    }
    cleaned = sentry_before_send(event, {})
    assert "a@b.it" not in str(cleaned)


def test_sentry_before_send_drops_the_query_string_with_pay_tokens():
    from config.logging_filters import sentry_before_send

    event = {
        "request": {
            "url": "https://shop.example/pay/ORDER1/?t=secret-token&x=1",
            "query_string": "t=secret-token&x=1",
        },
        "breadcrumbs": {
            "values": [{"data": {"url": "https://shop.example/pay/ORDER1/?t=secret-token"}}]
        },
        "message": "mail a@b.it",
    }
    cleaned = sentry_before_send(event, {})
    assert "secret-token" not in str(cleaned)
    assert cleaned["request"]["url"] == "https://shop.example/pay/ORDER1/"
    assert cleaned["request"]["query_string"] == ""
    assert "a@b.it" not in str(cleaned)


def test_sentry_before_send_scrubs_tokens_and_emails_at_any_depth():
    from config.logging_filters import sentry_before_send

    event = {
        "exception": {
            "values": [
                {
                    "value": "DB down on GET '/it/ordine/NR-1/?t=raw-access-tok'",
                    "stacktrace": {
                        "frames": [
                            {
                                "vars": {
                                    "request": "<WSGIRequest: GET '/it/ordine/NR-1/?t=raw2'>",
                                    "url": "/it/ordine/NR-1/paga/?x=1&p=raw-pay-tok",
                                    "payer": ["buyer@example.it"],
                                }
                            }
                        ]
                    },
                }
            ]
        },
        "extra": {"note": "see https://s.example/?p=raw3#top"},
    }
    text = str(sentry_before_send(event, {}))
    for secret in ("raw-access-tok", "raw2", "raw-pay-tok", "raw3", "buyer@example.it"):
        assert secret not in text
    assert "?t=[Filtered]" in text and "&p=[Filtered]" in text and "#top" in text


def test_sentry_client_takes_the_prod_options_and_collects_nothing_personal():
    import sentry_sdk

    from config.logging_filters import SENTRY_DATA_COLLECTION, sentry_before_send

    client = sentry_sdk.Client(
        dsn="http://public@127.0.0.1:9/0",  # closed local port: nothing is sent
        data_collection=SENTRY_DATA_COLLECTION,
        before_send=sentry_before_send,
        max_request_body_size="never",
        traces_sample_rate=0.0,
    )
    try:
        resolved = client.options["data_collection"]
        assert resolved["user_info"] is False
        assert resolved["stack_frame_variables"] is False
        assert resolved["http_bodies"] == []
        assert resolved["cookies"]["mode"] == "off"
        assert resolved["url_query_params"]["mode"] == "off"
        assert resolved["http_headers"]["request"]["mode"] == "off"
    finally:
        client.close()


@pytest.mark.django_db
def test_private_media_never_serves_label_pdfs(client, make_user, private_dir):
    """Label PDFs go only through the portal label route (it applies the retention rule)."""
    storages["private"].save("fulfilment/labels/7/x.pdf", ContentFile(b"%PDF-1.4"))
    client.force_login(make_user("o@example.it", "owner"))
    for path in (
        "fulfilment/labels/7/x.pdf",
        "fulfilment/labels/../labels/7/x.pdf",
        "other/../fulfilment/labels/7/x.pdf",
    ):
        assert client.get(f"/portal/media/{path}").status_code == 404
