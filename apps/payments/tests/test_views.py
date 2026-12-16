"""The JSON endpoints: create, capture, webhook (T01, T02, T41, T53, view level of T14-T17)."""

import json
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.core.models import RateBucket
from apps.orders import tokens
from apps.orders.models import Order
from apps.orders.services import ledger, pay_token
from apps.orders.tests.svc import make_customer
from apps.payments import views
from apps.payments.errors import WebhookRejected, WebhookVerifyUnavailable
from apps.payments.models import AttemptStatus, PaymentAttempt
from apps.payments.tests.helpers import balance_order, new_a, new_b, script_paid, start
from integrations.paypal.fake import FakePayPalClient

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]

CREATE = reverse("payments:create_attempt")
WEBHOOK = reverse("payments:webhook")


def capture_url(paypal_id: str) -> str:
    return reverse("payments:capture_attempt", args=[paypal_id])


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


def post(client, number, purpose="full", **extra):
    body = {"order_number": number, "purpose": purpose, **extra}
    return client.post(CREATE, json.dumps(body), content_type="application/json")


def grant_view(client, order):
    session = client.session
    tokens.set_grant(session, order.pk, order.access_token_hash)
    session.save()


def grant_pay(client, owner, staff, order):
    pay_token.issue_pay_token(order, actor=staff)
    order = Order.objects.get(pk=order.pk)
    session = client.session
    pay_token.set_pay_grant(session, order.pk, order.pay_token_hash, order.pay_token_expires_at)
    session.save()
    return order


# --- create: happy paths ----------------------------------------------------------------------
def test_create_and_capture_option_a_full(client, stocked):
    order = new_a(stocked)
    grant_view(client, order)
    r = post(client, order.number)
    assert r.status_code == 201 and r["Cache-Control"] == "no-store"
    paypal_id = r.json()["paypal_order_id"]
    att = PaymentAttempt.objects.get(paypal_order_id=paypal_id)
    assert att.amount == order.total
    script_paid(att)
    c = client.post(capture_url(paypal_id), "{}", content_type="application/json")
    assert c.status_code == 200 and c["Cache-Control"] == "no-store"
    assert c.json() == {"result": "paid", "order_number": order.number, "balance_due": "0.00"}
    assert Order.objects.get(pk=order.pk).status == "confirmed"


def test_create_and_capture_option_b_deposit(stocked):
    order = new_b(stocked)
    client = Client()
    client.force_login(order.user)
    r = post(client, order.number.lower(), "deposit")  # the number is normalised
    assert r.status_code == 201
    paypal_id = r.json()["paypal_order_id"]
    script_paid(PaymentAttempt.objects.get(paypal_order_id=paypal_id))
    c = client.post(capture_url(paypal_id))
    body = c.json()
    assert c.status_code == 200 and body["result"] == "partly_paid"
    assert Decimal(body["balance_due"]) == order.total - order.deposit_amount


def test_balance_with_a_pay_grant(owner, staff, stocked, client):
    order = balance_order(owner, staff, stocked, ready=True)
    order = grant_pay(client, owner, staff, order)
    r = post(client, order.number, "balance")
    assert r.status_code == 201
    paypal_id = r.json()["paypal_order_id"]
    att = PaymentAttempt.objects.get(paypal_order_id=paypal_id)
    assert att.via_pay_token and att.expires_at <= order.pay_token_expires_at
    script_paid(att)
    c = client.post(capture_url(paypal_id))
    assert c.status_code == 200 and c.json()["result"] == "paid"
    assert Order.objects.get(pk=order.pk).pay_token_used_at is not None


def test_balance_for_a_viewer(owner, staff, stocked, client):
    order = balance_order(owner, staff, stocked)
    client.force_login(order.user)
    ledger.record_staff_payment(order, method="cash", amount=Decimal("20.00"), actor=staff)
    r = post(client, order.number, "balance")
    assert r.status_code == 201
    att = PaymentAttempt.objects.get(paypal_order_id=r.json()["paypal_order_id"])
    assert att.amount == Decimal("30.00")


# --- T01: nothing client-controlled -----------------------------------------------------------
@pytest.mark.parametrize(
    "extra",
    [{"amount": "0.01"}, {"status": "paid"}, {"capture_id": "X1"}, {"anything": 1}],
)
def test_t01_extra_keys_are_a_400(client, stocked, extra):
    order = new_a(stocked)
    grant_view(client, order)
    r = post(client, order.number, **extra)
    assert r.status_code == 400 and not FakePayPalClient.calls
    assert PaymentAttempt.objects.count() == 0


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"[]",
        b'"x"',
        b"null",
        b"{}",
        b'{"order_number": "NR-2026-000001"}',
        b'{"order_number": 5, "purpose": "full"}',
        b'{"order_number": "NR-2026-000001", "purpose": "weekly"}',
        b'{"order_number": "bad", "purpose": "full"}',
        b"\xff\xfe",
    ],
)
def test_t01_bad_bodies_are_a_400(client, raw):
    r = client.post(CREATE, raw, content_type="application/json")
    assert r.status_code == 400 and r.json() == {"code": "bad_request"}


def test_t01_a_body_over_2kb_is_a_400(client, stocked):
    order = new_a(stocked)
    grant_view(client, order)
    r = post(client, order.number, pad="x" * 3000)
    assert r.status_code == 400


def test_t01_the_capture_body_is_ignored(client, stocked):
    order = new_a(stocked)
    grant_view(client, order)
    att = start(order)
    script_paid(att)
    body = json.dumps({"amount": "0.01", "status": "COMPLETED", "capture_id": "EVIL"})
    r = client.post(capture_url(att.paypal_order_id), body, content_type="application/json")
    assert r.status_code == 200
    from apps.orders.models import Payment

    (pay,) = Payment.objects.filter(order=order)
    assert pay.amount == order.total and "EVIL" not in str(pay.__dict__)


# --- T02: access -------------------------------------------------------------------------------
def test_t02_no_grant_and_missing_order_are_the_same_404(client, stocked):
    order = new_a(stocked)
    mine = post(client, order.number)
    missing = post(client, "NR-2026-999999")
    assert mine.status_code == missing.status_code == 404
    assert mine.content == missing.content and not FakePayPalClient.calls


def test_t02_another_customers_order_is_a_404(stocked):
    order = new_b(stocked)
    client = Client()
    client.force_login(make_customer())
    assert post(client, order.number, "deposit").status_code == 404
    assert not FakePayPalClient.calls


def test_t02_an_expired_grant_is_a_404(client, stocked):
    order = new_a(stocked)
    session = client.session
    session[tokens.GRANT_KEY] = {
        str(order.pk): [
            order.access_token_hash[: tokens.PREFIX_LEN],
            int(timezone.now().timestamp()) - 5,
        ]
    }
    session.save()
    assert post(client, order.number).status_code == 404


def test_t02_a_pay_grant_cannot_pay_full(owner, staff, stocked, client):
    order = balance_order(owner, staff, stocked, ready=True)
    order = grant_pay(client, owner, staff, order)
    assert post(client, order.number, "full").status_code == 404
    assert not FakePayPalClient.calls and PaymentAttempt.objects.count() == 0


def test_t02_capture_needs_access_to_the_attempts_order(client, stocked):
    order = new_a(stocked)
    att = start(order)
    assert client.post(capture_url(att.paypal_order_id)).status_code == 404
    assert client.post(capture_url("NOSUCHORDER1")).status_code == 404
    assert client.post(capture_url("bad id!")).status_code == 404
    assert not FakePayPalClient.calls_to("capture_order")
    assert PaymentAttempt.objects.get(pk=att.pk).status == AttemptStatus.CREATED


def test_t02_a_used_pay_grant_cannot_capture(owner, staff, stocked, client):
    order = balance_order(owner, staff, stocked, ready=True)
    order = grant_pay(client, owner, staff, order)
    paypal_id = post(client, order.number, "balance").json()["paypal_order_id"]
    pay_token.mark_pay_token_used(order)
    assert client.post(capture_url(paypal_id)).status_code == 404


# --- CSRF, methods, config ---------------------------------------------------------------------
def test_csrf_is_enforced_on_create_and_capture(stocked):
    order = new_a(stocked)
    client = Client(enforce_csrf_checks=True)
    grant_view(client, order)
    body = json.dumps({"order_number": order.number, "purpose": "full"})
    assert client.post(CREATE, body, content_type="application/json").status_code == 403
    assert client.post(capture_url("ABCDEFGHIJ")).status_code == 403
    assert not FakePayPalClient.calls
    token = "a" * 32
    client.cookies["csrftoken"] = token
    r = client.post(CREATE, body, content_type="application/json", HTTP_X_CSRFTOKEN=token)
    assert r.status_code == 201


@pytest.mark.parametrize("url", [CREATE, capture_url("ABCDEFGHIJ"), WEBHOOK])
def test_only_post_is_allowed(client, url):
    for method in ("get", "put", "delete", "patch"):
        r = getattr(client, method)(url)
        assert r.status_code == 405 and r["Cache-Control"] == "no-store"


def test_not_configured_is_503_without_touching_the_db(
    client, stocked, monkeypatch, django_assert_num_queries
):
    monkeypatch.setattr(views, "is_configured", lambda: False)
    with django_assert_num_queries(0):
        r = post(client, "NR-2026-000001")
    assert r.status_code == 503 and r.json() == {"code": "not_configured"}
    assert r["Cache-Control"] == "no-store"


# --- T41: purpose rules ------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("purpose", "code"),
    [("balance", "not_payable"), ("deposit", "wrong_purpose")],
)
def test_t41_refused_purposes_are_a_409_without_a_paypal_call(client, stocked, purpose, code):
    order = new_a(stocked)
    grant_view(client, order)
    r = post(client, order.number, purpose)
    assert r.status_code == 409 and r.json() == {"code": code}
    assert not FakePayPalClient.calls


def test_a_paypal_failure_on_create_is_a_503(client, stocked):
    from integrations.paypal import Timeout

    order = new_a(stocked)
    grant_view(client, order)
    FakePayPalClient.script("create_order", Timeout("slow"))
    r = post(client, order.number)
    assert r.status_code == 503 and r.json() == {"code": "unavailable"}


def test_a_declined_capture_asks_for_a_restart(client, stocked):
    from integrations.paypal import Declined

    order = new_a(stocked)
    grant_view(client, order)
    att = start(order)
    FakePayPalClient.script("capture_order", Declined("no", issue="INSTRUMENT_DECLINED"))
    r = client.post(capture_url(att.paypal_order_id))
    assert r.status_code == 402 and r.json()["restart"] is True


def test_a_closed_attempt_is_a_409(client, stocked):
    order = new_a(stocked)
    grant_view(client, order)
    first = start(order)
    # a second create now reuses the open attempt, so close it the way a replacement would
    PaymentAttempt.objects.filter(pk=first.pk).update(status=AttemptStatus.VOIDED)
    r = client.post(capture_url(first.paypal_order_id))
    assert r.status_code == 409 and r.json() == {"code": "attempt_closed"}


# --- T53: rate limits --------------------------------------------------------------------------
def test_t53_create_is_rate_limited_per_ip(client, stocked, monkeypatch):
    monkeypatch.setattr(views, "IP_LIMIT", 2)
    for _ in range(2):
        assert post(client, "NR-2026-999999").status_code == 404
    r = post(client, "NR-2026-999999")
    assert r.status_code == 429 and int(r["Retry-After"]) >= 1
    assert r["Cache-Control"] == "no-store" and r.json() == {"code": "rate_limited"}


def test_a_strangers_404s_never_fill_the_order_bucket(client, stocked, monkeypatch):
    monkeypatch.setattr(views, "ORDER_LIMIT", 2)
    order = new_a(stocked)
    stranger = Client()
    for _ in range(6):  # the stranger guesses the real number: always the same 404
        assert post(stranger, order.number).status_code == 404
    grant_view(client, order)
    assert post(client, order.number).status_code == 201  # the real customer still gets in


def test_the_order_bucket_still_limits_a_client_that_has_access(client, stocked, monkeypatch):
    monkeypatch.setattr(views, "ORDER_LIMIT", 2)
    order = new_a(stocked)
    grant_view(client, order)
    codes = [post(client, order.number).status_code for _ in range(3)]
    assert codes[-1] == 429 and 404 not in codes


def test_capture_strangers_do_not_fill_the_capture_bucket(client, stocked, monkeypatch):
    monkeypatch.setattr(views, "ORDER_LIMIT", 2)
    order = new_a(stocked)
    grant_view(client, order)
    paypal_id = post(client, order.number).json()["paypal_order_id"]
    stranger = Client()
    for _ in range(5):
        assert stranger.post(capture_url(paypal_id)).status_code == 404
    script_paid(PaymentAttempt.objects.get(paypal_order_id=paypal_id))
    assert client.post(capture_url(paypal_id)).status_code == 200


def test_the_webhook_ip_limit_is_30_a_minute():
    assert views.WEBHOOK_IP_LIMIT == 30


def test_t53_create_is_rate_limited_per_session(stocked, monkeypatch):
    monkeypatch.setattr(views, "SESSION_LIMIT", 2)
    client = Client()
    session = client.session
    session["x"] = 1
    session.save()
    for n in range(2):
        post(client, f"NR-2026-99999{n}")
    assert post(client, "NR-2026-999990").status_code == 429


def test_t53_capture_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(views, "IP_LIMIT", 2)
    for _ in range(2):
        assert client.post(capture_url("ABCDEFGHIJ")).status_code == 404
    r = client.post(capture_url("ABCDEFGHIJ"))
    assert r.status_code == 429 and int(r["Retry-After"]) >= 1


# --- webhook (T14-T17 at view level; the verification itself is WP4's) -------------------------
def test_webhook_passes_the_raw_bytes_and_headers_unchanged():
    raw = b'{"id": "WH-1",  "event_type":"X"}\n'  # odd spacing must survive
    with patch.object(views.webhooks, "receive_event") as receive:
        client = Client(enforce_csrf_checks=True)  # no CSRF needed
        r = client.post(
            WEBHOOK, raw, content_type="application/json", HTTP_PAYPAL_TRANSMISSION_ID="T1"
        )
    assert r.status_code == 200 and r.content == b"" and r["Cache-Control"] == "no-store"
    assert not r.cookies
    kw = receive.call_args.kwargs
    assert kw["raw_body"] == raw and kw["headers"]["Paypal-Transmission-Id"] == "T1"
    assert kw["client_ip"]


@pytest.mark.parametrize(
    ("exc", "status"), [(WebhookRejected, 400), (WebhookVerifyUnavailable, 500)]
)
def test_webhook_maps_errors(exc, status):
    with patch.object(views.webhooks, "receive_event", side_effect=exc("x")):
        r = Client().post(WEBHOOK, b"{}", content_type="application/json")
    assert r.status_code == status and r.content == b""


def test_webhook_is_rate_limited_per_ip(monkeypatch):
    monkeypatch.setattr(views, "WEBHOOK_IP_LIMIT", 2)
    with patch.object(views.webhooks, "receive_event") as receive:
        codes = [
            Client().post(WEBHOOK, b"{}", content_type="application/json").status_code
            for _ in range(3)
        ]
    assert codes == [200, 200, 429] and receive.call_count == 2


def test_an_unconfigured_check_does_not_apply_to_the_webhook(monkeypatch):
    monkeypatch.setattr(views, "is_configured", lambda: False)
    with patch.object(views.webhooks, "receive_event"):
        assert Client().post(WEBHOOK, b"{}", content_type="application/json").status_code == 200


def test_webhook_real_service_rejects_missing_headers_without_a_paypal_call():
    r = Client().post(WEBHOOK, b'{"id": "WH-1"}', content_type="application/json")
    assert r.status_code == 400 and r.content == b""
    assert not FakePayPalClient.calls
