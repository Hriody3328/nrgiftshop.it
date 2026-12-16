"""Owner refunds (S16, S17, A3, A8, A13): T25-T26, T28, T30, T32, T34 and the call rules."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import close_old_connections, connection
from django.utils import timezone

from apps.orders.errors import PaymentRefused, PermissionDeniedError, ValidationFailed
from apps.orders.models import Order, OrderCredit, Payment
from apps.orders.selectors import balance
from apps.orders.services import lifecycle
from apps.orders.tests.svc import paypal_in
from apps.payments.models import RefundAttempt, RefundStatus
from apps.payments.services import refunds
from apps.payments.tests.helpers import new_b
from apps.payments.tests.wp4_helpers import (
    alerts,
    paid_a_order,
    refund_answer,
    script_refund,
)
from integrations.paypal import NotConfigured, PayPalError, Timeout
from integrations.paypal.fake import FakePayPalClient

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def cancelling(stocked, owner):
    order, capture, _att = paid_a_order(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    order.refresh_from_db()
    assert order.status == "cancelling"
    return order, capture


# --- rules (T25) -------------------------------------------------------------------------------
def test_t25_staff_cannot_refund(stocked, owner, staff):
    order, capture = cancelling(stocked, owner)
    with pytest.raises(PermissionDeniedError):
        refunds.start_refund(order, capture, D("10.00"), "cancel", actor=staff)
    assert not RefundAttempt.objects.exists() and not FakePayPalClient.calls_to("refund_capture")


def test_t25_above_refundable_including_pending_is_refused(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    first = refunds.start_refund(order, capture, D("40.00"), "cancel", actor=owner)
    assert first.status == RefundStatus.PENDING  # held: a timeout leaves it in flight
    assert refunds.refundable(capture) == D("15.90")
    with pytest.raises(PaymentRefused):
        refunds.start_refund(order, capture, D("15.91"), "cancel", actor=owner)
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1


def test_amount_and_reason_validation(stocked, owner):
    order, capture = cancelling(stocked, owner)
    for bad in (D("0"), D("-1"), D("1.005")):
        with pytest.raises(ValidationFailed):
            refunds.start_refund(order, capture, bad, "cancel", actor=owner)
    for reason in ("dashboard", "bogus", ""):
        with pytest.raises(ValidationFailed):
            refunds.start_refund(order, capture, D("1.00"), reason, actor=owner)
    assert not FakePayPalClient.calls_to("refund_capture")


def test_reason_must_fit_the_order_status(stocked, owner):
    order, capture, _ = paid_a_order(stocked)  # Confirmed
    for reason in ("cancel", "refused", "late", "correction"):
        with pytest.raises(PaymentRefused):
            refunds.start_refund(order, capture, D("5.00"), reason, actor=owner)
    assert not FakePayPalClient.calls_to("refund_capture")


def test_capture_must_be_a_paypal_payment_of_this_order(stocked, owner):
    order, _capture = cancelling(stocked, owner)
    _other, other_capture, _ = paid_a_order(stocked, "CAP9", ip="ip-9")
    with pytest.raises(PaymentRefused):
        refunds.start_refund(order, other_capture, D("5.00"), "cancel", actor=owner)
    with pytest.raises(PaymentRefused):
        refunds.start_refund(order, 10**9, D("5.00"), "cancel", actor=owner)
    assert not FakePayPalClient.calls_to("refund_capture")


def test_correction_is_limited_to_the_overpayment_minus_pending_corrections(stocked, owner):
    order, capture, _ = paid_a_order(stocked)
    extra = paypal_in(order, "10.00")  # a second PayPal row: the order is now overpaid by 10
    second = Payment.objects.filter(order=extra, kind="payment").order_by("id").last()
    assert second is not None and balance(order).balance == D("-10.00")
    with pytest.raises(PaymentRefused):
        refunds.start_refund(order, second, D("10.01"), "correction", actor=owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    held = refunds.start_refund(order, second, D("6.00"), "correction", actor=owner)
    assert held.status == RefundStatus.PENDING
    with pytest.raises(PaymentRefused):  # 6 is pending and will carry no credit
        refunds.start_refund(order, second, D("5.00"), "correction", actor=owner)
    choices = refunds.refund_choices(order)
    by_id = {c.capture.pk: c for c in choices}
    assert by_id[second.pk].limits == {"correction": D("4.00")}
    assert by_id[capture.pk].limits.get("correction") == D("4.00")


def test_refund_choices_per_capture_and_reason(stocked, owner):
    order, capture = cancelling(stocked, owner)
    [choice] = refunds.refund_choices(order)
    assert choice.capture.pk == capture.pk and choice.refundable == D("55.90")
    assert choice.limits == {"cancel": D("55.90")}  # `return` is never offered here
    assert choice.reasons == ("cancel",)


# --- the call (T30, T32, T34) ------------------------------------------------------------------
def test_t30_full_cancel_refund_completes_and_finishes_the_cancel(stocked, owner):
    order, capture = cancelling(stocked, owner)
    script_refund(capture, D("55.90"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.COMPLETED and att.credit is not None
    order.refresh_from_db()
    assert order.status == "cancelled"
    [call] = FakePayPalClient.calls_to("refund_capture")
    assert call.kwargs["request_id"] == call.kwargs["custom_id"] == str(att.request_id)
    assert call.kwargs["currency"] == "EUR" and call.kwargs["capture_id"] == "CAP1"
    assert len(FakePayPalClient.calls_to("get_refund")) == 1  # the gate input is a GET by id


def test_partial_cancel_refund_then_the_rest(stocked, owner):
    order, capture = cancelling(stocked, owner)
    script_refund(capture, D("20.00"), rid="REFA")
    one = refunds.start_refund(order, capture, D("20.00"), "cancel", actor=owner)
    assert one.status == RefundStatus.COMPLETED
    order.refresh_from_db()
    assert order.status == "cancelling"  # money is still held
    script_refund(capture, D("35.90"), rid="REFB")
    two = refunds.start_refund(order, capture, D("35.90"), "cancel", actor=owner)
    assert two.status == RefundStatus.COMPLETED
    order.refresh_from_db()
    assert order.status == "cancelled" and refunds.refundable(capture) == 0


def test_t32_refused_deposit_refund_keeps_the_balance_at_zero(stocked, owner, staff):
    order = new_b(stocked)
    paypal_in(order, str(order.deposit_amount))
    lifecycle.confirm_b(order, actor=staff)
    lifecycle.ready(order, actor=staff)
    lifecycle.refuse_delivery(order, actor=owner, reason="not home", deposit="refund")
    capture = Payment.objects.get(order=order, kind="payment")
    script_refund(capture, order.deposit_amount)
    att = refunds.start_refund(order, capture, order.deposit_amount, "refused", actor=owner)
    assert att.status == RefundStatus.COMPLETED
    b = balance(Order.objects.get(pk=order.pk))
    assert b.balance == 0 and b.paid == 0
    assert OrderCredit.objects.filter(order=order).exists()


def test_t34_a_refund_never_exceeds_the_capture_even_with_late_rows(stocked, owner):
    order, capture = cancelling(stocked, owner)
    script_refund(capture, D("55.90"))
    refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    with pytest.raises(PaymentRefused):
        refunds.start_refund(order, capture, D("0.01"), "cancel", actor=owner)


def test_definite_refusal_closes_the_attempt_as_failed_and_alerts(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script(
        "refund_capture", PayPalError("no", status_code=422, issue="CAPTURE_FULLY_REFUNDED")
    )
    att = refunds.start_refund(order, capture, D("10.00"), "cancel", actor=owner)
    assert att.status == RefundStatus.FAILED and "CAPTURE_FULLY_REFUNDED" in att.error_text
    assert alerts("refund of 10.00") >= 1
    assert refunds.refundable(capture) == D("55.90")  # nothing is held any more
    FakePayPalClient.reset()
    FakePayPalClient.script("refund_capture", NotConfigured("no keys"))
    att2 = refunds.start_refund(order, capture, D("10.00"), "cancel", actor=owner)
    assert att2.status == RefundStatus.FAILED


def test_get_refund_failure_keeps_the_id_and_reconcile_finishes_without_a_second_call(
    stocked, owner
):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", refund_answer(capture, D("55.90")))
    FakePayPalClient.script("get_refund", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.PENDING and att.paypal_refund_id == "REF1"
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90")))
    done = refunds.retry_refund(att.pk)
    assert done.status == RefundStatus.COMPLETED
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1


def test_pending_refund_stays_pending_until_paypal_settles_it(stocked, owner):
    order, capture = cancelling(stocked, owner)
    script_refund(capture, D("55.90"), status="PENDING")
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.PENDING and att.paypal_refund_id == "REF1"
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90")))
    assert refunds.retry_refund(att.pk).status == RefundStatus.COMPLETED


# --- T28: the idempotency window ---------------------------------------------------------------
def test_t28_timeout_inside_the_window_repeats_with_the_same_request_id(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.PENDING and att.first_call_at is not None
    script_refund(capture, D("55.90"))
    done = refunds.retry_refund(att.pk)
    assert done.status == RefundStatus.COMPLETED
    first, second = FakePayPalClient.calls_to("refund_capture")
    assert first.kwargs["request_id"] == second.kwargs["request_id"] == str(att.request_id)


def test_t28_outside_the_window_it_becomes_unknown_with_an_alert_and_no_second_call(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    RefundAttempt.objects.filter(pk=att.pk).update(
        first_call_at=timezone.now()
        - refunds.PAYPAL_REFUND_IDEMPOTENCY_WINDOW
        - timedelta(minutes=1)
    )
    result = refunds.retry_refund(att.pk)
    assert result.status == RefundStatus.UNKNOWN and result.finished_at is not None
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1
    assert alerts("Check the PayPal dashboard") >= 1
    order.refresh_from_db()
    assert order.status == "cancelling"  # nothing is in flight now; the owner decides


# --- T26: two refunds at once -> one PayPal call -----------------------------------------------
@pytest.mark.django_db(transaction=True)
def test_t26_two_parallel_full_refunds_make_one_paypal_call(stocked, owner, shop_ready):
    order, capture = cancelling(stocked, owner)
    script_refund(capture, D("55.90"))
    barrier = threading.Barrier(2)

    def go() -> str:
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
            return "ok"
        except PaymentRefused:
            return "refused"
        finally:
            connection.close()

    with ThreadPoolExecutor(2) as pool:
        results = sorted(f.result() for f in [pool.submit(go), pool.submit(go)])
    assert results == ["ok", "refused"]
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1
    assert RefundAttempt.objects.count() == 1
    assert Payment.objects.filter(order=order, kind="refund").count() == 1


def test_request_ids_are_unique_per_attempt(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"), Timeout("slow"))
    a = refunds.start_refund(order, capture, D("10.00"), "cancel", actor=owner)
    b = refunds.start_refund(order, capture, D("10.00"), "cancel", actor=owner)
    assert a.request_id != b.request_id and isinstance(a.request_id, uuid.UUID)
