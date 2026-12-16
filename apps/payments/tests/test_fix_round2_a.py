"""Fix round 2, package A: unknown refunds in the correction limit, repeated unverified reversals,
a failing reversal GET, refund retries after a definite refusal, the written-twice refund, a
PENDING refund on an unknown attempt, and the sweep's money-risk flag."""

from decimal import Decimal

import pytest

from apps.orders.errors import PaymentRefused
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.paypal_events import PAYPAL_REVIEW_REASON
from apps.orders.services import lifecycle
from apps.orders.services.review import clear_review, flag_review
from apps.orders.tests.svc import paypal_in
from apps.payments.models import RefundAttempt, RefundStatus, WebhookStatus
from apps.payments.services import gate, refunds, sweep
from apps.payments.tests.test_sweep import paypal_says
from apps.payments.tests.test_webhooks import _limiter_and_breaker, run  # noqa: F401
from apps.payments.tests.wp4_helpers import (
    alerts,
    deliver,
    event,
    paid_a_order,
    refund_answer,
)
from integrations.paypal import NotConfigured, NotFound, PayPalError, Timeout
from integrations.paypal.fake import FakePayPalClient, refund_json
from integrations.paypal.protocol import parse_refund

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def cancelling(stocked, owner):
    order, capture, _att = paid_a_order(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    order.refresh_from_db()
    return order, capture


def pending_refund(order, capture, owner, amount="55.90", reason="cancel"):
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    return refunds.start_refund(order, capture, D(amount), reason, actor=owner)


# --- 1 -----------------------------------------------------------------------------------------
def test_f1_unknown_correction_refund_holds_the_overpayment_on_every_capture(stocked, owner):
    order, cap1, _ = paid_a_order(stocked)
    paypal_in(order, "10.00")
    cap2 = Payment.objects.filter(order=order, kind="payment").order_by("id").last()
    att = pending_refund(order, cap2, owner, "10.00", "correction")
    RefundAttempt.objects.filter(pk=att.pk).update(status=RefundStatus.UNKNOWN)
    by_id = {c.capture.pk: c for c in refunds.refund_choices(order)}
    assert "correction" not in by_id[cap1.pk].limits
    with pytest.raises(PaymentRefused):
        refunds.start_refund(order, cap1, D("10.00"), "correction", actor=owner)


# --- 2 and 3 -----------------------------------------------------------------------------------
def reversal(capture, rid, event_id):
    deliver(
        "PAYMENT.CAPTURE.REVERSED",
        refund_json(id=rid, capture_id=capture.paypal_capture_id or "", amount="55.90"),
        event_id,
        resource_type="refund",
    )
    run()


def test_f2_a_second_unverified_reversal_is_recorded_again(stocked, owner):
    order, capture, _ = paid_a_order(stocked)
    FakePayPalClient.script("get_refund", NotFound("no", status_code=404))
    reversal(capture, "REVA", "WH-A")
    assert Order.objects.get(pk=order.pk).needs_review
    clear_review(order, actor=owner, reason="checked")
    assert not Order.objects.get(pk=order.pk).needs_review
    FakePayPalClient.script("get_refund", NotFound("no", status_code=404))
    reversal(capture, "REVB", "WH-B")
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "paypal_reversal_unverified"
    events = OrderEvent.objects.filter(order=order, type=PAYPAL_REVIEW_REASON)
    assert events.filter(reason="paypal_reversal_unverified").count() == 2
    assert alerts("could not verify") >= 2


def test_f3_a_failing_reversal_get_flags_now_and_keeps_the_event_for_retry(stocked):
    order, capture, _ = paid_a_order(stocked)
    FakePayPalClient.script("get_refund", Timeout("slow"))
    reversal(capture, "REVT", "WH-T")
    order.refresh_from_db()
    assert order.needs_review
    assert event("WH-T").status != WebhookStatus.OK
    assert not Payment.objects.filter(kind="reversal").exists()


# --- 4 -----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "refusal",
    [PayPalError("no", status_code=422, issue="CAPTURE_FULLY_REFUNDED"), NotConfigured("no keys")],
)
def test_f4_a_definite_refusal_on_a_retry_is_unknown_not_failed(stocked, owner, refusal):
    order, capture = cancelling(stocked, owner)
    att = pending_refund(order, capture, owner)
    assert att.status == RefundStatus.PENDING and att.first_call_at is not None
    FakePayPalClient.script("refund_capture", refusal)
    after = refunds.retry_refund(att.pk)
    assert after.status == RefundStatus.UNKNOWN
    assert refunds.refundable(capture) == 0  # still held
    assert alerts("Check the PayPal dashboard") >= 1


def test_f4_a_definite_refusal_on_the_first_call_still_fails(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script(
        "refund_capture", PayPalError("no", status_code=422, issue="CAPTURE_FULLY_REFUNDED")
    )
    att = refunds.start_refund(order, capture, D("10.00"), "cancel", actor=owner)
    assert att.status == RefundStatus.FAILED


# --- 5 -----------------------------------------------------------------------------------------
def test_f5_a_refund_already_in_the_ledger_closes_the_portal_attempt(stocked, owner):
    order, capture = cancelling(stocked, owner)
    att = pending_refund(order, capture, owner)
    row = Payment.objects.create(
        order=order,
        kind="refund",
        method="paypal",
        amount=D("55.90"),
        related_payment=capture,
        paypal_refund_id="REFDUP",
    )
    refund = parse_refund(refund_answer(capture, D("55.90"), rid="REFDUP"))
    out = gate.record_refund(att.pk, refund)
    assert out.verdict == gate.Verdict.DUPLICATE
    att.refresh_from_db()
    assert att.status == RefundStatus.COMPLETED
    assert att.paypal_refund_id == "REFDUP" and att.payment_id == row.pk
    assert Payment.objects.filter(paypal_refund_id="REFDUP").count() == 1
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1


# --- 6 -----------------------------------------------------------------------------------------
def test_f6_a_pending_refund_on_an_unknown_attempt_goes_back_to_pending(stocked, owner):
    order, capture = cancelling(stocked, owner)
    att = pending_refund(order, capture, owner)
    RefundAttempt.objects.filter(pk=att.pk).update(status=RefundStatus.UNKNOWN)
    refund = parse_refund(
        refund_answer(capture, D("55.90"), status="PENDING", custom_id=str(att.request_id))
    )
    out = gate.record_refund(att.pk, refund)
    assert out.verdict == gate.Verdict.PENDING
    att.refresh_from_db()
    assert att.status == RefundStatus.PENDING and att.paypal_refund_id == "REF1"
    assert att.finished_at is None


def test_f6_release_refuses_an_unknown_refund_with_a_paypal_id(stocked, owner):
    order, capture = cancelling(stocked, owner)
    att = pending_refund(order, capture, owner)
    RefundAttempt.objects.filter(pk=att.pk).update(
        status=RefundStatus.UNKNOWN, paypal_refund_id="REFK"
    )
    with pytest.raises(PaymentRefused):
        refunds.release_unknown_refund(att.pk, actor=owner)


# --- 7 -----------------------------------------------------------------------------------------
def test_f7_a_sweep_mismatch_is_recorded_even_when_the_order_is_flagged_already(stocked):
    order, _capture, att = paid_a_order(stocked)
    flag_review(order, "something_else")
    paypal_says(att, status="REFUNDED")
    assert sweep.run_sweep()["mismatches"] == 1
    assert OrderEvent.objects.filter(
        order=order, type=PAYPAL_REVIEW_REASON, reason="paypal_mismatch"
    ).exists()
