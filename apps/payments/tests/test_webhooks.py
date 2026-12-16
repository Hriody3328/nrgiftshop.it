"""Webhooks (S7, S19, S20, A1, A7, R6): T14-T20, T27, T29, T33, T44 (stored data), T52, T55."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.orders.models import Order, OrderCredit, Payment
from apps.orders.selectors import balance
from apps.orders.services import lifecycle
from apps.payments.errors import WebhookRejected, WebhookVerifyUnavailable
from apps.payments.models import (
    AttemptStatus,
    PaymentAttempt,
    PayPalWebhookEvent,
    RefundAttempt,
    RefundStatus,
    WebhookStatus,
)
from apps.payments.services import refunds, webhooks
from apps.payments.tests.helpers import capture_json, new_a, start
from apps.payments.tests.wp4_helpers import (
    alerts,
    alerts_titled,
    deliver,
    event,
    event_bytes,
    hook_headers,
    paid_a_order,
    refund_answer,
)
from integrations.paypal import NotFound, PayPalError, Timeout
from integrations.paypal.fake import (
    FakePayPalClient,
    declined_capture,
    pending_capture,
    refund_json,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def run(**kw) -> int:
    return webhooks.process_due_events(**kw)


def verify_calls() -> int:
    return len(FakePayPalClient.calls_to("verify_webhook_signature"))


def capturing(stocked, **kw) -> PaymentAttempt:
    att = start(new_a(stocked, **kw))
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.CAPTURING)
    att.refresh_from_db()
    return att


def cancelling_paid(stocked, owner):
    order, capture, _ = paid_a_order(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    return order, capture


# --- receive_event: the cheap checks (T16) -----------------------------------------------------
class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the rate limiter refuses."""

    in_atomic_block = False

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _limiter_and_breaker(monkeypatch):
    from django.core.cache import cache

    from apps.core import ratelimit
    from apps.core.models import RateBucket

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    RateBucket.objects.all().delete()
    cache.clear()


def receive(raw: bytes | None = None, headers=None, ip: str = "203.0.113.7") -> None:
    webhooks.receive_event(
        raw_body=raw if raw is not None else event_bytes("PAYMENT.CAPTURE.COMPLETED", {"id": "C"}),
        headers=hook_headers() if headers is None else headers,
        client_ip=ip,
    )


@pytest.mark.parametrize(
    "case",
    ["no_cert", "no_sig", "no_id", "no_time", "no_algo", "stale", "future", "big", "notjson",
     "array", "no_event_type", "bad_event_id", "empty_body", "bad_time"],
)  # fmt: skip
def test_t16_cheap_checks_reject_before_any_outbound_call(case):
    headers = hook_headers()
    raw = event_bytes("PAYMENT.CAPTURE.COMPLETED", {"id": "C"})
    if case.startswith("no_") and case not in ("no_event_type",):
        name = {
            "no_cert": "PAYPAL-CERT-URL",
            "no_sig": "PAYPAL-TRANSMISSION-SIG",
            "no_id": "PAYPAL-TRANSMISSION-ID",
            "no_time": "PAYPAL-TRANSMISSION-TIME",
            "no_algo": "PAYPAL-AUTH-ALGO",
        }[case]
        headers.pop(name)
    elif case == "stale":
        headers = hook_headers(timezone.now() - timedelta(minutes=6))
    elif case == "future":
        headers = hook_headers(timezone.now() + timedelta(minutes=6))
    elif case == "bad_time":
        headers["PAYPAL-TRANSMISSION-TIME"] = "yesterday"
    elif case == "big":
        raw = b'{"id": "X", "event_type": "A.B", "pad": "' + b"a" * (256 * 1024) + b'"}'
    elif case == "notjson":
        raw = b"not json"
    elif case == "array":
        raw = b"[1, 2]"
    elif case == "no_event_type":
        raw = json.dumps({"id": "WH-1"}).encode()
    elif case == "bad_event_id":
        raw = json.dumps({"id": "../../x", "event_type": "A.B"}).encode()
    elif case == "empty_body":
        raw = b""
    with pytest.raises(WebhookRejected):
        receive(raw, headers)
    assert not FakePayPalClient.calls  # not even the verify call
    assert not PayPalWebhookEvent.objects.exists()


def test_headers_are_matched_case_insensitively():
    FakePayPalClient.script("verify_webhook_signature", True)
    lower = {k.lower(): v for k, v in hook_headers().items()}
    receive(headers=lower)
    assert PayPalWebhookEvent.objects.count() == 1


# --- signature (T14, T17, T18) -----------------------------------------------------------------
@pytest.mark.django_db(transaction=True)
def test_t14_bad_signature_is_a_400_and_nothing_is_stored():
    FakePayPalClient.script("verify_webhook_signature", False)
    with pytest.raises(WebhookRejected):
        receive()
    assert verify_calls() == 1 and not PayPalWebhookEvent.objects.exists()


@pytest.mark.parametrize("error", [Timeout("slow"), PayPalError("boom", status_code=500)])
def test_t17_verify_failure_is_a_500_and_nothing_is_stored(error):
    FakePayPalClient.script("verify_webhook_signature", error)
    with pytest.raises(WebhookVerifyUnavailable):
        receive()
    assert not PayPalWebhookEvent.objects.exists()


def test_t18_the_verify_call_gets_the_raw_bytes_unchanged(settings):
    raw = (
        b'{ "id" : "WH-RAW",\n  "event_type":"PAYMENT.CAPTURE.COMPLETED",  "resource":{"id":"C"} }'
    )
    FakePayPalClient.script("verify_webhook_signature", True)
    receive(raw)
    [call] = FakePayPalClient.calls_to("verify_webhook_signature")
    assert call.kwargs["raw_body"] == raw
    assert call.kwargs["webhook_id"] == settings.PAYPAL_WEBHOOK_ID


@pytest.mark.django_db(transaction=True)
def test_t52_signature_failure_spike_alerts_once():
    for n in range(5):  # one address each: the per-IP breaker is not what this test is about
        FakePayPalClient.script("verify_webhook_signature", False)
        with pytest.raises(WebhookRejected):
            receive(ip=f"ip-{n}")
    assert alerts_titled("signature failures") == 0
    for n in range(5, 8):  # the 6th and later failures in the hour
        FakePayPalClient.script("verify_webhook_signature", False)
        with pytest.raises(WebhookRejected):
            receive(ip=f"ip-{n}")
    assert alerts_titled("signature failures") == 1  # one owner, one alert


# --- abuse guards: per-IP breaker, global verify cap, 4xx from verify (S19) ---------------------
@pytest.mark.django_db(transaction=True)
def test_an_ip_with_three_failed_signatures_is_refused_without_calling_paypal():
    for _ in range(3):
        FakePayPalClient.script("verify_webhook_signature", False)
        with pytest.raises(WebhookRejected):
            receive()
    assert verify_calls() == 3
    with pytest.raises(WebhookRejected):
        receive()
    assert verify_calls() == 3  # the 4th never reached PayPal
    FakePayPalClient.script("verify_webhook_signature", True)
    receive(ip="198.51.100.9")  # another address is not affected
    assert verify_calls() == 4 and PayPalWebhookEvent.objects.count() == 1


def test_the_ip_breaker_counter_is_keyed_by_a_hash_not_the_address(caplog):
    FakePayPalClient.script("verify_webhook_signature", False)
    with caplog.at_level("DEBUG"), pytest.raises(WebhookRejected):
        receive(ip="203.0.113.7")
    assert "203.0.113.7" not in caplog.text
    from django.core.cache import cache

    assert cache.get(webhooks._fail_key("203.0.113.7")) == 1
    assert "203.0.113.7" not in webhooks._fail_key("203.0.113.7")


def test_the_global_verify_cap_answers_500_so_paypal_retries(monkeypatch):
    monkeypatch.setattr(webhooks, "VERIFY_CAP", 2)
    for _ in range(2):
        FakePayPalClient.script("verify_webhook_signature", True)
        receive()
    with pytest.raises(WebhookVerifyUnavailable):
        receive()
    assert verify_calls() == 2 and PayPalWebhookEvent.objects.count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("status", [400, 404, 422])
def test_a_4xx_from_verify_is_a_rejection_that_counts(status):
    FakePayPalClient.script("verify_webhook_signature", PayPalError("bad", status_code=status))
    with pytest.raises(WebhookRejected):
        receive()
    from django.core.cache import cache

    assert cache.get(webhooks._fail_key("203.0.113.7")) == 1
    assert not PayPalWebhookEvent.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_4xx_rejections_feed_the_signature_spike_alert():
    for n in range(8):
        FakePayPalClient.script("verify_webhook_signature", PayPalError("bad", status_code=400))
        with pytest.raises(WebhookRejected):
            receive(ip=f"ip-{n}")
    assert alerts_titled("signature failures") == 1


@pytest.mark.parametrize("status", [401, 403, 408, 429, 500, 503])
def test_auth_quota_and_5xx_from_verify_are_unavailable_and_not_counted(status):
    FakePayPalClient.script("verify_webhook_signature", PayPalError("x", status_code=status))
    with pytest.raises(WebhookVerifyUnavailable):
        receive()
    from django.core.cache import cache

    assert cache.get(webhooks._fail_key("203.0.113.7")) is None


# --- storing and duplicates (T15, T44) ---------------------------------------------------------
def test_valid_event_is_stored_received_and_due_now():
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPX"})
    ev = event()
    assert ev.status == WebhookStatus.RECEIVED and ev.tries == 0
    assert ev.event_type == "PAYMENT.CAPTURE.COMPLETED"
    assert ev.resource_type == "capture" and ev.resource_id == "CAPX"
    assert ev.next_try_at <= timezone.now()


def test_t15_duplicate_is_a_no_op_only_when_ok_or_ignored():
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPX"})
    for status in (WebhookStatus.OK, WebhookStatus.IGNORED):
        PayPalWebhookEvent.objects.update(status=status, tries=3)
        deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPX"})
        ev = event()
        assert ev.status == status and ev.tries == 3
    assert PayPalWebhookEvent.objects.count() == 1


def test_t15_an_error_event_is_made_due_again_and_a_failed_one_gets_fresh_tries():
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPX"})
    later = timezone.now() + timedelta(hours=2)
    PayPalWebhookEvent.objects.update(status=WebhookStatus.ERROR, tries=4, next_try_at=later)
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPX"})
    ev = event()
    assert ev.status == WebhookStatus.RECEIVED and ev.tries == 4 and ev.next_try_at < later
    PayPalWebhookEvent.objects.update(status=WebhookStatus.FAILED, tries=8)
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPX"})
    ev = event()
    assert ev.status == WebhookStatus.RECEIVED and ev.tries == 0
    assert PayPalWebhookEvent.objects.count() == 1


def test_t44_stored_data_carries_no_payer_data_and_only_paypal_headers():
    resource = capture_json_with_payer()
    deliver("PAYMENT.CAPTURE.COMPLETED", resource)
    ev = event()
    body = bytes(ev.raw_body).decode()
    for secret in ("mario.rossi", "Mario", "Rossi", "PAYERID123", "Via Roma", "shop@example.com"):
        assert secret not in body
    assert json.loads(body)["resource"]["id"] == "CAPPAYER"
    assert ev.headers and all(k.startswith("PAYPAL-") for k in ev.headers)


def capture_json_with_payer():
    from integrations.paypal.fake import completed_capture

    data = completed_capture(id="CAPPAYER")
    data["payer"] = {
        "name": {"given_name": "Mario", "surname": "Rossi"},
        "email_address": "mario.rossi@example.com",
        "payer_id": "PAYERID123",
        "address": {"address_line_1": "Via Roma 1"},
    }
    return data


# --- processing: capture events (T19, T20, T55) ------------------------------------------------
def test_t55_capture_completed_records_via_get_capture(stocked):
    att = capturing(stocked)
    FakePayPalClient.script("get_capture", capture_json(att, "CAPW"))
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPW"})
    assert run() == 1
    assert event().status == WebhookStatus.OK
    row = Payment.objects.get(paypal_capture_id="CAPW")
    assert row.amount == att.amount
    assert Order.objects.get(pk=att.order_id).status == "confirmed"
    assert FakePayPalClient.calls_to("get_capture")[-1].kwargs == {"capture_id": "CAPW"}
    run()  # nothing due any more
    assert Payment.objects.filter(paypal_capture_id="CAPW").count() == 1


def test_t19_an_altered_amount_in_the_payload_is_ignored_the_refetched_one_is_used(stocked):
    att = capturing(stocked)
    FakePayPalClient.script("get_capture", capture_json(att, "CAPW"))
    forged = capture_json(att, "CAPW", amount="0.01")
    deliver("PAYMENT.CAPTURE.COMPLETED", forged)
    run()
    assert Payment.objects.get(paypal_capture_id="CAPW").amount == att.amount


def test_t55_capture_pending_moves_the_attempt_to_pending(stocked):
    att = capturing(stocked)
    FakePayPalClient.script(
        "get_capture",
        pending_capture(
            id="CAPP",
            amount=f"{att.amount:.2f}",
            custom_id=str(att.public_id),
            order_id=att.paypal_order_id,
        ),
    )
    deliver("PAYMENT.CAPTURE.PENDING", {"id": "CAPP"})
    run()
    assert event().status == WebhookStatus.OK
    att.refresh_from_db()
    assert att.status == AttemptStatus.PENDING and att.paypal_capture_id == "CAPP"
    assert not Payment.objects.exists()


@pytest.mark.parametrize("name", ["PAYMENT.CAPTURE.DENIED", "PAYMENT.CAPTURE.DECLINED"])
def test_t55_capture_denied_declines_the_attempt_and_alerts_when_waiting(stocked, name):
    att = capturing(stocked)
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.PENDING)
    FakePayPalClient.script(
        "get_capture",
        declined_capture(id="CAPD", amount=f"{att.amount:.2f}", order_id=att.paypal_order_id),
    )
    deliver(name, {"id": "CAPD"})
    run()
    assert event().status == WebhookStatus.OK
    att.refresh_from_db()
    assert att.status == AttemptStatus.DECLINED
    assert alerts("CAPD") >= 1 and not Payment.objects.exists()


def test_completed_event_for_a_capture_that_is_still_pending_is_retried(stocked):
    att = capturing(stocked)
    FakePayPalClient.script(
        "get_capture",
        pending_capture(
            id="CAPP",
            amount=f"{att.amount:.2f}",
            custom_id=str(att.public_id),
            order_id=att.paypal_order_id,
        ),
    )
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPP"})
    run()
    assert event().status == WebhookStatus.ERROR


def test_t20_processing_failure_backs_off_then_fails_with_an_alert(stocked):
    FakePayPalClient.script_always("get_capture", Timeout("slow"))
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPZ"})
    expected_minutes = [1, 5, 15, 60, 180, 180, 180]
    for tries, minutes in enumerate(expected_minutes, start=1):
        assert run() == 1
        ev = event()
        assert ev.status == WebhookStatus.ERROR and ev.tries == tries
        wait = ev.next_try_at - timezone.now()
        assert timedelta(minutes=minutes - 1) < wait <= timedelta(minutes=minutes)
        assert run() == 0  # not due yet: nothing happens
        PayPalWebhookEvent.objects.update(next_try_at=timezone.now() - timedelta(seconds=1))
    assert run() == 1  # the 8th try
    ev = event()
    assert ev.status == WebhookStatus.FAILED and ev.tries == 8
    assert alerts_titled("webhook event failed") == 1
    assert run() == 0


def test_a_leased_event_is_not_claimed_twice():
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPZ"})
    first = webhooks._claim_next()
    assert first is not None and webhooks._claim_next() is None
    assert event().tries == 1


# --- processing: refunds (T27, T29, T55, A7) ---------------------------------------------------
def test_t27_webhook_before_the_refund_id_is_stored_matches_by_custom_id(stocked, owner):
    order, capture = cancelling_paid(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.PENDING and att.paypal_refund_id is None
    FakePayPalClient.script(
        "get_refund",
        refund_answer(capture, D("55.90"), rid="REFW", custom_id=str(att.request_id)),
    )
    deliver("PAYMENT.CAPTURE.REFUNDED", refund_json(id="REFW"), resource_type="refund")
    run()
    assert event().status == WebhookStatus.OK
    att.refresh_from_db()
    assert att.status == RefundStatus.COMPLETED and att.paypal_refund_id == "REFW"
    assert att.credit is not None and att.reason == "cancel"
    assert Payment.objects.filter(kind="refund").count() == 1
    assert Order.objects.get(pk=order.pk).status == "cancelled"
    # the same refund announced again by another event: still one row
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90"), rid="REFW"))
    deliver("PAYMENT.CAPTURE.REFUNDED", refund_json(id="REFW"), "WH-2", resource_type="refund")
    run()
    assert Payment.objects.filter(kind="refund").count() == 1
    assert not RefundAttempt.objects.filter(reason="dashboard").exists()


def test_a7_a_pending_attempt_without_a_refund_id_makes_the_event_wait(stocked, owner):
    order, capture = cancelling_paid(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    # PayPal did not echo our custom_id here: the event cannot be matched yet
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90"), rid="REFW"))
    deliver("PAYMENT.CAPTURE.REFUNDED", refund_json(id="REFW"), resource_type="refund")
    run()
    assert event().status == WebhookStatus.ERROR
    assert not Payment.objects.filter(kind="refund").exists()
    att.refresh_from_db()
    assert att.status == RefundStatus.PENDING


def test_t29_dashboard_refund_via_webhook_no_credit_flagged(stocked):
    order, capture, _ = paid_a_order(stocked)
    FakePayPalClient.script("get_refund", refund_answer(capture, D("20.00"), rid="REFD"))
    deliver("PAYMENT.CAPTURE.REFUNDED", refund_json(id="REFD"), resource_type="refund")
    run()
    assert event().status == WebhookStatus.OK
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "dashboard_refund"
    row = Payment.objects.get(kind="refund")
    assert row.amount == D("20.00") and row.paypal_refund_id == "REFD"
    assert not OrderCredit.objects.filter(order=order).exists()
    assert RefundAttempt.objects.get(paypal_refund_id="REFD").reason == "dashboard"


def test_refund_of_a_capture_we_do_not_have_waits_and_is_retried():
    FakePayPalClient.script_always(
        "get_refund", refund_json(id="REFZ", capture_id="UNKNOWNCAP", amount="5.00")
    )
    deliver("PAYMENT.CAPTURE.REFUNDED", refund_json(id="REFZ"), resource_type="refund")
    run()
    assert event().status == WebhookStatus.ERROR
    assert not Payment.objects.exists()


def test_t55_refund_pending_and_failed_update_the_portal_refund(stocked, owner):
    order, capture = cancelling_paid(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    custom = str(att.request_id)
    FakePayPalClient.script(
        "get_refund",
        refund_answer(capture, D("55.90"), rid="REFQ", status="PENDING", custom_id=custom),
    )
    deliver("PAYMENT.REFUND.PENDING", refund_json(id="REFQ"), resource_type="refund")
    run()
    att.refresh_from_db()
    assert event().status == WebhookStatus.OK
    assert att.status == RefundStatus.PENDING and att.paypal_refund_id == "REFQ"
    FakePayPalClient.script(
        "get_refund",
        refund_answer(capture, D("55.90"), rid="REFQ", status="FAILED", custom_id=custom),
    )
    deliver("PAYMENT.REFUND.FAILED", refund_json(id="REFQ"), "WH-2", resource_type="refund")
    run()
    att.refresh_from_db()
    assert att.status == RefundStatus.FAILED
    assert alerts("refund of 55.90") >= 1
    assert not Payment.objects.filter(kind="refund").exists()


def test_refund_update_without_an_attempt_is_ignored(stocked):
    _order, capture, _ = paid_a_order(stocked)
    FakePayPalClient.script(
        "get_refund", refund_answer(capture, D("5.00"), rid="REFN", status="PENDING")
    )
    deliver("PAYMENT.REFUND.PENDING", refund_json(id="REFN"), resource_type="refund")
    run()
    assert event().status == WebhookStatus.IGNORED


# --- processing: reversals (T33, R6), disputes, others -----------------------------------------
def test_t33_reversal_via_webhook_flags_blocks_delivery_and_writes_once(stocked, owner, staff):
    order, capture, _ = paid_a_order(stocked)
    FakePayPalClient.script_always(
        "get_refund", refund_answer(capture, D("55.90"), rid="REVX", custom_id=None)
    )
    deliver("PAYMENT.CAPTURE.REVERSED", refund_json(id="REVX"), resource_type="refund")
    run()
    assert event().status == WebhookStatus.OK
    order.refresh_from_db()
    assert order.needs_review and balance(order).balance == D("55.90")
    rev = Payment.objects.get(kind="reversal")
    assert rev.paypal_refund_id == "REVX" and rev.related_payment_id == capture.pk
    deliver("PAYMENT.CAPTURE.REVERSED", refund_json(id="REVX"), "WH-2", resource_type="refund")
    run()
    assert Payment.objects.filter(kind="reversal").count() == 1
    assert FakePayPalClient.calls_to("get_refund")[0].kwargs == {"refund_id": "REVX"}


def test_r6_an_unfetchable_reversal_flags_and_alerts_and_writes_no_money(stocked):
    order, capture, _ = paid_a_order(stocked)
    FakePayPalClient.script("get_refund", NotFound("no such refund", status_code=404))
    deliver(
        "PAYMENT.CAPTURE.REVERSED",
        refund_json(id="REVY", capture_id=capture.paypal_capture_id or "", amount="55.90"),
        resource_type="refund",
    )
    run()
    assert event().status == WebhookStatus.OK
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "paypal_reversal_unverified"
    assert not Payment.objects.filter(kind="reversal").exists()
    assert alerts("could not verify") >= 1


def test_r6_a_reversal_for_an_unknown_capture_only_alerts():
    FakePayPalClient.script("get_refund", NotFound("no", status_code=404))
    deliver("PAYMENT.CAPTURE.REVERSED", refund_json(id="REVQ", capture_id="NOPE"))
    run()
    assert event().status == WebhookStatus.OK and not Payment.objects.exists()
    assert alerts("cannot match") >= 1


def dispute(status="OPEN", capture_id="CAP1", outcome=None):
    data = {
        "dispute_id": "PP-D-100",
        "status": status,
        "disputed_transactions": [{"seller_transaction_id": capture_id}],
    }
    if outcome:
        data["dispute_outcome"] = {"outcome_code": outcome}
    return data


@pytest.mark.parametrize("name", ["CUSTOMER.DISPUTE.CREATED", "CUSTOMER.DISPUTE.UPDATED"])
def test_t55_dispute_flags_the_order_and_alerts_without_money(stocked, name):
    order, _capture, _ = paid_a_order(stocked)
    before = Payment.objects.count()
    deliver(name, dispute(), resource_type="dispute")
    run()
    assert event().status == WebhookStatus.OK
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "dispute"
    assert Payment.objects.count() == before and alerts("PP-D-100") >= 1
    assert not FakePayPalClient.calls_to("get_refund")


def test_t55_dispute_resolved_alerts_with_the_outcome_and_changes_no_money(stocked):
    order, _capture, _ = paid_a_order(stocked)
    before = Payment.objects.count()
    deliver(
        "CUSTOMER.DISPUTE.RESOLVED",
        dispute("RESOLVED", outcome="RESOLVED_SELLER_FAVOUR"),
        resource_type="dispute",
    )
    run()
    assert event().status == WebhookStatus.OK
    assert alerts("RESOLVED_SELLER_FAVOUR") >= 1
    assert Payment.objects.count() == before
    assert not Order.objects.get(pk=order.pk).needs_review  # no flag change, no reinstatement (R7)


def test_dispute_for_an_unknown_transaction_only_alerts():
    deliver("CUSTOMER.DISPUTE.CREATED", dispute(capture_id="NOPE"), resource_type="dispute")
    run()
    assert event().status == WebhookStatus.OK and alerts("PP-D-100") >= 1


def test_t55_every_other_event_type_is_ignored():
    for n, name in enumerate(
        ["CHECKOUT.ORDER.APPROVED", "PAYMENT.AUTHORIZATION.CREATED", "BILLING.PLAN.CREATED"]
    ):
        deliver(name, {"id": f"X{n}"}, f"WH-{n}")
    assert run() == 3
    assert set(PayPalWebhookEvent.objects.values_list("status", flat=True)) == {"ignored"}
    assert not FakePayPalClient.calls_to("get_capture")


# --- budgets (T51) -----------------------------------------------------------------------------
def test_t51_processing_stops_at_the_limit_and_the_budget_oldest_first():
    for n in range(3):
        deliver("CHECKOUT.ORDER.APPROVED", {"id": f"X{n}"}, f"WH-{n}")
    assert run(budget_seconds=0) == 0
    assert run(limit=2) == 2
    assert list(PayPalWebhookEvent.objects.order_by("id").values_list("status", flat=True)) == [
        "ignored",
        "ignored",
        "received",
    ]
    assert run() == 1
