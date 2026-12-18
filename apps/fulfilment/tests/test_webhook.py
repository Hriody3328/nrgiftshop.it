"""T54: the Sendcloud webhook (signature, store + apply, duplicates, ordering, limits)."""

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.core.models import RateBucket
from apps.fulfilment.models import SendcloudWebhookEvent, Shipment
from apps.fulfilment.services import labels
from apps.notify.models import NotificationOutbox
from apps.orders.models import Order, OrderEvent

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]

URL = reverse("fulfilment:sendcloud_webhook")
SECRET = "test-sc-secret"
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses."""

    in_atomic_block = False

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _limiter(monkeypatch):
    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    RateBucket.objects.all().delete()


def sign(raw: bytes, secret: str = SECRET) -> str:
    return hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()


def body(parcel_id: int, status_id: int, at: datetime = T0, **extra) -> bytes:
    data = {
        "action": "parcel_status_changed",
        "timestamp": ms(at),
        "carrier_status_change_timestamp": ms(at),
        "parcel": {"id": parcel_id, "status": {"id": status_id, "message": f"status {status_id}"}},
    }
    data.update(extra)
    return json.dumps(data).encode()


def send(raw: bytes, signature: str | None = None, client: Client | None = None):
    client = client or Client()
    return client.post(
        URL,
        raw,
        content_type="application/json",
        headers={"Sendcloud-Signature": sign(raw) if signature is None else signature},
    )


@pytest.fixture
def shipment(staff, sendcloud_order):
    return labels.create_label(sendcloud_order.pk, actor=staff)


def test_valid_event_updates_the_carrier_status_only(shipment, sendcloud_order):
    parcel = shipment.sendcloud_parcel_id
    response = send(body(parcel, 3))
    assert response.status_code == 200 and response.json() == {"ok": True}
    assert response["Cache-Control"] == "no-store"
    shipment.refresh_from_db()
    assert shipment.status == "in_transit"
    assert shipment.carrier_status_code == "3" and shipment.carrier_status_text == "status 3"
    assert shipment.carrier_status_at == T0
    event = SendcloudWebhookEvent.objects.get()
    assert event.result == "ok" and event.parcel_id == parcel and event.processed_at is not None
    assert bytes(event.raw_body).startswith(b"{")


def test_bad_signature_is_401_and_stores_nothing(shipment):
    raw = body(shipment.sendcloud_parcel_id, 3)
    for header in ("", "deadbeef", sign(raw, "other-secret")):
        response = send(raw, header)
        assert response.status_code == 401 and response.json() == {"code": "bad_signature"}
    assert not SendcloudWebhookEvent.objects.exists()
    shipment.refresh_from_db()
    assert shipment.status == "label_created"


def test_duplicate_delivery_is_ok_with_one_row(shipment):
    raw = body(shipment.sendcloud_parcel_id, 3)
    assert send(raw).status_code == 200 and send(raw).status_code == 200
    assert SendcloudWebhookEvent.objects.count() == 1


def test_stale_event_is_ignored_by_carrier_time_not_processing_time(shipment):
    parcel = shipment.sendcloud_parcel_id
    send(body(parcel, 11, T0 + timedelta(hours=2)))
    # processed later (higher `timestamp`) but the carrier changed it earlier
    late = body(
        parcel,
        3,
        T0,
        timestamp=ms(T0 + timedelta(hours=5)),
        carrier_status_change_timestamp=ms(T0 + timedelta(hours=1)),
    )
    assert send(late).status_code == 200
    shipment.refresh_from_db()
    assert shipment.status == "delivered_by_carrier" and shipment.carrier_status_code == "11"
    assert SendcloudWebhookEvent.objects.order_by("id").last().result == "stale"


def test_null_carrier_timestamp_changes_neither_status_nor_clock(shipment):
    parcel = shipment.sendcloud_parcel_id
    send(body(parcel, 3, T0))
    raw = body(
        parcel, 11, carrier_status_change_timestamp=None, timestamp=ms(T0 + timedelta(hours=9))
    )
    assert send(raw).status_code == 200
    shipment.refresh_from_db()
    assert shipment.status == "in_transit" and shipment.carrier_status_code == "3"
    assert shipment.carrier_status_at == T0
    assert SendcloudWebhookEvent.objects.order_by("id").last().result == "ok"


def test_same_time_is_stale_only_when_the_status_is_unchanged(shipment):
    parcel = shipment.sendcloud_parcel_id
    send(body(parcel, 3, T0))
    send(body(parcel, 3, T0, pad="a"))  # same time, same status id
    assert SendcloudWebhookEvent.objects.order_by("id").last().result == "stale"
    send(body(parcel, 11, T0))  # same time, another status id: applied
    shipment.refresh_from_db()
    assert shipment.status == "delivered_by_carrier" and shipment.carrier_status_code == "11"


def test_the_webhook_stores_a_missing_tracking_number_normalised(shipment):
    Shipment.objects.filter(pk=shipment.pk).update(tracking_number="")
    parcel = shipment.sendcloud_parcel_id
    send(
        body(
            parcel, 3, T0, parcel={"id": parcel, "status": {"id": 3}, "tracking_number": "ab 12-34"}
        )
    )
    shipment.refresh_from_db()
    assert shipment.tracking_number == "AB12-34"
    # an existing number is never overwritten
    send(
        body(
            parcel,
            3,
            T0 + timedelta(hours=1),
            parcel={"id": parcel, "status": {"id": 3}, "tracking_number": "OTHER-9999"},
        )
    )
    shipment.refresh_from_db()
    assert shipment.tracking_number == "AB12-34"


def test_error_rows_keep_an_integer_parcel_id():
    send(b'{"action": "x", "parcel": {"id": 7, "status": {"id": 3}}}')
    assert SendcloudWebhookEvent.objects.get().parcel_id == 7
    send(b'{"action": "x", "parcel": {"id": "8", "status": {"id": 3}}}')
    assert SendcloudWebhookEvent.objects.get(result="error", parcel_id__isnull=True)


def test_cancelled_at_sendcloud_after_shipping_is_a_problem_with_one_alert(
    staff, owner, sendcloud_order, shipment
):
    from apps.fulfilment.services import shipping

    shipping.ship_order(sendcloud_order.pk, actor=staff)
    NotificationOutbox.objects.all().delete()
    parcel = shipment.sendcloud_parcel_id
    send(body(parcel, 2000, T0))
    shipment.refresh_from_db()
    sendcloud_order.refresh_from_db()
    assert shipment.status == "problem" and shipment.voided_at is None
    assert sendcloud_order.status == "shipped"
    alerts = NotificationOutbox.objects.count()
    assert alerts >= 1
    send(body(parcel, 2000, T0 + timedelta(hours=1)))
    assert NotificationOutbox.objects.count() == alerts


def test_unknown_parcel_is_ok_and_recorded(shipment):
    assert send(body(424242, 3)).status_code == 200
    assert SendcloudWebhookEvent.objects.get().result == "unknown_parcel"


def test_voided_shipment_is_ignored_never_500(staff, sendcloud_order, shipment):
    parcel = shipment.sendcloud_parcel_id
    labels.void_label(shipment.pk, actor=staff, reason="retrack")
    response = send(body(parcel, 3))
    assert response.status_code == 200
    assert SendcloudWebhookEvent.objects.get().result == "ignored"
    shipment.refresh_from_db()
    assert shipment.status == "voided" and shipment.carrier_status_code == ""


def test_carrier_delivered_leaves_the_order_shipped_with_no_delivered_event(
    staff, sendcloud_order, shipment
):
    from apps.fulfilment.selectors import carrier_delivered_ids, with_shipment
    from apps.fulfilment.services import shipping

    shipping.ship_order(sendcloud_order.pk, actor=staff)
    send(body(shipment.sendcloud_parcel_id, 11))
    shipment.refresh_from_db()
    sendcloud_order.refresh_from_db()
    assert shipment.status == "delivered_by_carrier" and sendcloud_order.status == "shipped"
    assert not OrderEvent.objects.filter(order=sendcloud_order, type="delivered").exists()
    assert list(carrier_delivered_ids()) == [sendcloud_order.pk]
    row = with_shipment(Order.objects.filter(pk=sendcloud_order.pk)).get()
    assert row.ship_status == "delivered_by_carrier" and row.ship_tracking == "FAKETRACK123"


def test_unconfirmed_status_id_is_neutral(shipment):
    assert send(body(shipment.sendcloud_parcel_id, 777)).status_code == 200
    shipment.refresh_from_db()
    assert shipment.status == "label_created" and shipment.carrier_status_code == "777"
    assert not NotificationOutbox.objects.exists()


def test_cancelled_at_sendcloud_voids_an_unused_label(shipment):
    send(body(shipment.sendcloud_parcel_id, 2000))
    shipment.refresh_from_db()
    assert shipment.status == "voided" and shipment.voided_at is not None


def test_problem_alerts_once(staff, owner, sendcloud_order, shipment):
    parcel = shipment.sendcloud_parcel_id
    send(body(parcel, 1002, T0))
    first = NotificationOutbox.objects.count()
    assert first >= 1
    send(body(parcel, 1002, T0 + timedelta(hours=1)))
    assert NotificationOutbox.objects.count() == first
    shipment.refresh_from_db()
    assert shipment.status == "problem"
    row = NotificationOutbox.objects.first()
    assert sendcloud_order.number in str(row.context)
    assert "FAKETRACK" not in str(row.context)


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"[1, 2]",
        b'{"action": "parcel_status_changed"}',
        b'{"action": "x", "timestamp": 1, "parcel": {"id": "7", "status": {"id": 3}}}',
        b'{"action": "x", "parcel": {"id": 7, "status": {"id": 3}}}',
    ],
)
def test_bad_shape_is_400_and_stored_as_error(raw):
    response = send(raw)
    assert response.status_code == 400 and response.json() == {"code": "bad_request"}
    assert SendcloudWebhookEvent.objects.get().result == "error"
    assert send(raw).status_code == 400  # a retry stays a 400, one row
    assert SendcloudWebhookEvent.objects.count() == 1


def test_other_actions_are_ignored(shipment):
    raw = body(shipment.sendcloud_parcel_id, 3, action="integration_connected")
    assert send(raw).status_code == 200
    assert SendcloudWebhookEvent.objects.get().result == "ignored"
    shipment.refresh_from_db()
    assert shipment.status == "label_created"


def test_too_large_is_413(shipment):
    raw = body(shipment.sendcloud_parcel_id, 3, pad="x" * 70_000)
    assert send(raw).status_code == 413
    assert not SendcloudWebhookEvent.objects.exists()


def test_not_configured_is_404(shipment):
    with override_settings(SENDCLOUD_SENDER_ADDRESS_ID=""):
        assert send(body(shipment.sendcloud_parcel_id, 3)).status_code == 404
    assert not SendcloudWebhookEvent.objects.exists()


def test_only_post(shipment):
    for method in ("get", "put", "delete"):
        assert getattr(Client(), method)(URL).status_code == 405


def test_csrf_is_not_required():
    client = Client(enforce_csrf_checks=True)
    assert send(body(1, 3), client=client).status_code == 200


def test_429_only_after_repeated_bad_signatures(shipment):
    raw = body(shipment.sendcloud_parcel_id, 3)
    codes = [send(raw, "bad").status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]
    response = send(raw, "bad")
    assert response.status_code == 429 and int(response["Retry-After"]) >= 1
    assert not SendcloudWebhookEvent.objects.exists()


def test_a_burst_of_valid_events_is_never_429(shipment):
    parcel = shipment.sendcloud_parcel_id
    codes = [send(body(parcel, 3, T0 + timedelta(seconds=i))).status_code for i in range(60)]
    assert set(codes) == {200}


def test_the_webhook_takes_no_order_lock(shipment):
    raw = body(shipment.sendcloud_parcel_id, 3)
    with CaptureQueriesContext(connection) as ctx:
        assert send(raw).status_code == 200
    locks = [q["sql"] for q in ctx.captured_queries if "FOR UPDATE" in q["sql"]]
    assert locks and all('"fulfilment_shipment"' in sql for sql in locks)
    assert not any('"orders_order"' in sql for sql in locks)


def test_a_database_error_is_500(shipment, monkeypatch):
    from django.db import DatabaseError

    from apps.fulfilment.services import webhooks

    def boom(*args, **kwargs):
        raise DatabaseError("down")

    monkeypatch.setattr(webhooks, "_apply", boom)
    assert send(body(shipment.sendcloud_parcel_id, 3)).status_code == 500
    assert not SendcloudWebhookEvent.objects.exists()
