"""Fix round 1, package A (money core): refund after failed, stuck `capturing`, timers, races,
unknown refunds, money-risk alerts, the request budget, attempt reuse and caps."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.notify.models import NotificationOutbox
from apps.orders.errors import PaymentRefused, PermissionDeniedError
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.paypal_events import PAYPAL_REVIEW_REASON
from apps.orders.services import lifecycle
from apps.orders.services.review import flag_review
from apps.payments.models import AttemptStatus, PaymentAttempt, RefundAttempt, RefundStatus
from apps.payments.services import attempts, gate, reconcile, refunds
from apps.payments.services.attempts import Access
from apps.payments.services.gate import Verdict
from apps.payments.tests.helpers import approved_order, capture_json, new_a, start
from apps.payments.tests.wp4_helpers import alerts, paid_a_order, refund_answer
from integrations.paypal import InvalidAmount, NotConfigured, PayPalError, Timeout
from integrations.paypal.fake import (
    FakePayPalClient,
    completed_order,
    order_json,
    pending_capture,
)
from integrations.paypal.protocol import parse_capture, parse_refund

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal
MINUTES = timedelta(minutes=1)


def titled(text: str) -> int:
    return NotificationOutbox.objects.filter(context__title__icontains=text).count()


def status_of(att: PaymentAttempt) -> str:
    att.refresh_from_db()
    return att.status


def capturing(stocked, started: timedelta = 5 * MINUTES, **kw) -> PaymentAttempt:
    att = start(new_a(stocked, **kw))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=AttemptStatus.CAPTURING, capture_started_at=timezone.now() - started
    )
    att.refresh_from_db()
    return att


def done_order(att: PaymentAttempt, capture_id: str = "CAPZ", amount: str | None = None) -> dict:
    return completed_order(
        order_id=att.paypal_order_id or "",
        capture_id=capture_id,
        amount=amount or f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
    )


def old_enough(att: RefundAttempt) -> None:
    RefundAttempt.objects.filter(pk=att.pk).update(
        first_call_at=timezone.now() - 5 * MINUTES, created_at=timezone.now() - 5 * MINUTES
    )


def cancelling(stocked, owner):
    order, capture, _ = paid_a_order(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    order.refresh_from_db()
    return order, capture


# --- 1. a refund PayPal completed after our attempt failed / went unknown ------------------------
@pytest.mark.parametrize("closed", [RefundStatus.FAILED, RefundStatus.UNKNOWN])
def test_refund_completed_after_a_failed_or_unknown_attempt_is_booked_and_flagged(
    stocked, owner, closed
):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", PayPalError("bad", status_code=400, issue="X"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.FAILED
    RefundAttempt.objects.filter(pk=att.pk).update(status=closed)
    refund = parse_refund(refund_answer(capture, D("55.90"), custom_id=str(att.request_id)))
    out = gate.record_refund(att.pk, refund)
    assert out.verdict == Verdict.RECORDED and "refund_after_failed" in out.risk
    att.refresh_from_db()
    assert att.status == RefundStatus.COMPLETED and att.payment is not None
    assert Payment.objects.filter(order=order, kind="refund").count() == 1
    order.refresh_from_db()
    assert order.needs_review and "refund_after_failed" in order.review_reason
    assert OrderEvent.objects.filter(order=order, type=PAYPAL_REVIEW_REASON).exists()
    assert titled("refund needs a look") == 1
    assert refunds.refundable(capture) == 0


def test_a_failed_refund_that_paypal_also_shows_failed_stays_failed(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", PayPalError("bad", status_code=400, issue="X"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    refund = parse_refund(refund_answer(capture, D("55.90"), status="FAILED"))
    assert gate.record_refund(att.pk, refund).reason == "already_failed"


@pytest.mark.parametrize(
    ("status", "issue", "expected"),
    [
        (409, "DUPLICATE_REQUEST_ID", RefundStatus.PENDING),
        (422, "PREVIOUS_REQUEST_IN_PROGRESS", RefundStatus.PENDING),
        (422, "SOMETHING_NEW", RefundStatus.PENDING),
        (403, None, RefundStatus.PENDING),
        (401, None, RefundStatus.PENDING),
        (422, "REFUND_AMOUNT_EXCEEDED", RefundStatus.FAILED),
        (422, "CAPTURE_FULLY_REFUNDED", RefundStatus.FAILED),
        (403, "PERMISSION_DENIED", RefundStatus.FAILED),
        (400, "INVALID_REQUEST", RefundStatus.FAILED),
    ],
)
def test_only_a_definite_refusal_fails_the_refund_attempt(stocked, owner, status, issue, expected):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", PayPalError("x", status_code=status, issue=issue))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == expected


def test_no_keys_is_a_definite_refusal(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", NotConfigured("no keys"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.FAILED


def test_reconcile_leaves_a_refund_alone_while_the_owners_request_may_still_run(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.PENDING
    reconcile.run_reconcile()
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1  # first_call_at is under 90 s old
    old_enough(att)
    FakePayPalClient.script("refund_capture", refund_answer(capture, D("55.90")))
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90")))
    reconcile.run_reconcile()
    assert len(FakePayPalClient.calls_to("refund_capture")) == 2
    att.refresh_from_db()
    assert att.status == RefundStatus.COMPLETED


# --- 2. `capturing` can never stay in flight with no alert --------------------------------------
@pytest.mark.parametrize("failure", ["get_capture_times_out", "invalid_amount", "orphan_order_id"])
def test_capturing_over_30_minutes_without_a_verified_answer_goes_to_the_owner(stocked, failure):
    att = capturing(stocked, started=5 * 60 * MINUTES)
    if failure == "get_capture_times_out":
        FakePayPalClient.script_always("get_order", done_order(att))
        FakePayPalClient.script_always("get_capture", Timeout("x"))
    elif failure == "invalid_amount":
        FakePayPalClient.script_always("get_order", InvalidAmount("55.905"))
    else:  # a capture of another PayPal order: the gate cannot place it
        FakePayPalClient.script_always("get_order", done_order(att))
        FakePayPalClient.script_always(
            "get_capture", capture_json(att, "CAPZ", order_id="SOMEOTHERORDER")
        )
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.NEEDS_OWNER
    order = Order.objects.get(pk=att.order_id)
    assert order.needs_review and "payment_unverified" in order.review_reason
    assert titled("could not be verified") == 1
    reconcile.run_reconcile()  # nothing repeats
    assert titled("could not be verified") == 1


def test_capturing_before_30_minutes_with_an_unreadable_answer_changes_nothing(stocked):
    att = capturing(stocked, started=10 * MINUTES)
    FakePayPalClient.script_always("get_order", InvalidAmount("55.905"))
    stats = reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURING and stats["errors"] == 1


def test_pending_over_24_hours_is_flagged_even_when_the_get_fails(stocked):
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=AttemptStatus.PENDING,
        paypal_capture_id="CAPP",
        capture_started_at=timezone.now() - timedelta(hours=25),
    )
    FakePayPalClient.script_always("get_capture", Timeout("x"))
    reconcile.run_reconcile()
    order = Order.objects.get(pk=att.order_id)
    assert order.needs_review and order.review_reason == "payment_pending_long"
    assert alerts("still shows a payment as pending") == 1


def test_a_completed_capture_without_an_order_id_closes_the_hint_attempt(stocked):
    att = capturing(stocked)
    capture = parse_capture(capture_json(att, "CAPN", order_id=None))
    out = gate.record_capture(capture, attempt=att)
    assert out.verdict == Verdict.ORPHAN and out.attempt_id == att.pk
    assert status_of(att) == AttemptStatus.NEEDS_OWNER  # never left in flight
    order = Order.objects.get(pk=att.order_id)
    assert order.needs_review and "unlocated" in order.review_reason
    assert not Payment.objects.filter(paypal_capture_id="CAPN").exists()


# --- 3. / 4. timers and races ---------------------------------------------------------------------
def test_a_new_capture_try_starts_its_own_timer_and_resume_count(stocked):
    from integrations.paypal import Declined

    att = start(new_a(stocked))
    FakePayPalClient.script("capture_order", Declined("no", issue="INSTRUMENT_DECLINED"))
    with pytest.raises(Exception):  # noqa: B017  PaymentDeclined
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    PaymentAttempt.objects.filter(pk=att.pk).update(
        capture_started_at=timezone.now() - 40 * MINUTES, check_count=2
    )
    FakePayPalClient.script("capture_order", Timeout("slow"))
    attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    att.refresh_from_db()
    assert timezone.now() - att.capture_started_at < MINUTES and att.check_count == 0
    FakePayPalClient.script_always("get_order", approved_order(att))
    PaymentAttempt.objects.filter(pk=att.pk).update(capture_started_at=timezone.now() - 5 * MINUTES)
    FakePayPalClient.script("capture_order", Timeout("slow"))
    reconcile.run_reconcile()  # 5 minutes into THIS try: resumed, not failed as stuck
    assert status_of(att) == AttemptStatus.CAPTURING
    assert len(FakePayPalClient.calls_to("capture_order")) == 3


def test_returning_to_created_resets_the_timer_and_the_count(stocked):
    att = capturing(stocked)
    PaymentAttempt.objects.filter(pk=att.pk).update(check_count=2)
    FakePayPalClient.script("get_order", order_json(id=att.paypal_order_id, status="CREATED"))
    reconcile.run_reconcile()
    att.refresh_from_db()
    assert att.status == AttemptStatus.CREATED and att.check_count == 0
    assert timezone.now() - att.capture_started_at < MINUTES


def test_reconcile_skips_an_attempt_a_live_request_still_holds(stocked):
    young = capturing(stocked, started=30 * timedelta(seconds=1))
    approved_young = start(new_a(stocked, ip="ip-2"))
    PaymentAttempt.objects.filter(pk=approved_young.pk).update(
        created_at=timezone.now() - 10 * MINUTES,
        capture_started_at=timezone.now() - timedelta(seconds=20),
    )
    FakePayPalClient.script_always("get_order", approved_order(approved_young))
    reconcile.run_reconcile()
    assert not FakePayPalClient.calls_to("get_order")
    assert not FakePayPalClient.calls_to("capture_order")
    assert status_of(young) == AttemptStatus.CAPTURING
    assert status_of(approved_young) == AttemptStatus.CREATED


# --- 5. a PENDING capture on a closed attempt ---------------------------------------------------
def test_pending_capture_on_a_closed_attempt_is_flagged_and_watched_until_it_settles(stocked):
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=AttemptStatus.VOIDED, finished_at=timezone.now() - 60 * MINUTES
    )

    def pending_for_att():
        return pending_capture(
            id="CAPLP",
            amount=f"{att.amount:.2f}",
            custom_id=str(att.public_id),
            order_id=att.paypal_order_id,
        )

    FakePayPalClient.script_always(
        "get_order",
        completed_order(capture=pending_for_att(), order_id=att.paypal_order_id,
                        amount=f"{att.amount:.2f}", custom_id=str(att.public_id),
                        invoice_id=att.invoice_id),
    )  # fmt: skip
    FakePayPalClient.script_always("get_capture", pending_for_att())
    reconcile.run_reconcile()
    order = Order.objects.get(pk=att.order_id)
    assert order.needs_review and "late_capture_pending" in order.review_reason
    assert titled("pending after the attempt closed") == 1
    att.refresh_from_db()
    assert att.last_paypal_status == "PENDING" and att.paypal_capture_id == "CAPLP"
    # 100 hours later it is still checked (past the 72 h window), once every 30 minutes
    PaymentAttempt.objects.filter(pk=att.pk).update(
        finished_at=timezone.now() - timedelta(hours=100),
        final_check_at=timezone.now() - 31 * MINUTES,
    )
    before = len(FakePayPalClient.calls_to("get_order"))
    reconcile.run_reconcile()
    assert len(FakePayPalClient.calls_to("get_order")) > before
    assert titled("pending after the attempt closed") == 1  # flagged once
    # it settles: COMPLETED is booked (late, flagged), then the checks stop
    FakePayPalClient.script_always("get_capture", capture_json(att, "CAPLP"))
    PaymentAttempt.objects.filter(pk=att.pk).update(final_check_at=timezone.now() - 31 * MINUTES)
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURED
    assert Payment.objects.filter(paypal_capture_id="CAPLP").count() == 1


# --- 6. unknown refunds hold their amount; the owner can release them ---------------------------
def unknown_refund(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    RefundAttempt.objects.filter(pk=att.pk).update(status=RefundStatus.UNKNOWN)
    att.refresh_from_db()
    return order, capture, att


def test_refundable_holds_the_amount_of_an_unknown_refund(stocked, owner):
    _order, capture, att = unknown_refund(stocked, owner)
    assert refunds.refundable(capture) == 0
    assert att.status == RefundStatus.UNKNOWN


def test_release_unknown_refund_is_owner_only_and_frees_the_amount(stocked, owner, staff):
    order, capture, att = unknown_refund(stocked, owner)
    with pytest.raises(PermissionDeniedError):
        refunds.release_unknown_refund(att.pk, actor=staff)
    released = refunds.release_unknown_refund(att.pk, actor=owner)
    assert released.status == RefundStatus.FAILED
    assert refunds.refundable(capture) == D("55.90")
    with pytest.raises(PaymentRefused):  # only an unknown one
        refunds.release_unknown_refund(att.pk, actor=owner)
    # the owner may refund again, and a late COMPLETED of the released one is still booked
    refund = parse_refund(refund_answer(capture, D("55.90"), custom_id=str(att.request_id)))
    out = gate.record_refund(att.pk, refund)
    assert out.recorded and "refund_after_failed" in out.risk
    order.refresh_from_db()


# --- 7. money risks are never hidden by an earlier flag ----------------------------------------
def test_a_chargeback_after_a_dashboard_refund_still_alerts_and_leaves_an_event(stocked, owner):
    order, capture, _ = paid_a_order(stocked)
    first = gate.record_dashboard_refund(
        capture, parse_refund(refund_answer(capture, D("5.00"), rid="REFD"))
    )
    assert first.flagged == "dashboard_refund"
    out = gate.record_reversal(capture, resource_id="REVX", amount=D("10.00"))
    assert out.recorded and out.flagged == ""  # the flag was set already: nothing new set
    assert "reversal" in out.risk
    assert titled("reversal") == 1
    events = OrderEvent.objects.filter(order=order, type=PAYPAL_REVIEW_REASON)
    assert {e.data["key"] for e in events} == {"paypal-dashboard-refund-REFD", "paypal-risk-REVX"}
    # classifying the dashboard refund never clears the flag that now also hides the chargeback
    gate.classify_dashboard_refund(first.payment, reason="return", actor=owner)
    order.refresh_from_db()
    assert order.needs_review


def test_a_misfit_capture_on_an_already_flagged_order_still_alerts(stocked):
    order = new_a(stocked)
    att = start(order)
    flag_review(order, "something_else")
    out = gate.record_capture(
        parse_capture(capture_json(att, "CAPM", amount="10.00")),
        attempt=None,
    )
    assert out.recorded and out.flagged == "" and "amount_differs" in out.risk
    assert titled("capture needs a look") == 1
    assert OrderEvent.objects.filter(
        order=order, type=PAYPAL_REVIEW_REASON, data__key="paypal-risk-CAPM"
    ).exists()
    att.refresh_from_db()
    assert "amount_differs" in att.status_reason  # the real reason, not "late"


# --- 8. one capture request stays inside its time budget ---------------------------------------
class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def paid_after(clock: Clock, seconds: float, att: PaymentAttempt):
    def answer(**_kw):
        clock.t += seconds  # the capture call takes this long
        return done_order(att, "CAPB")

    return answer


def test_the_capture_get_is_skipped_when_less_than_5_seconds_of_the_budget_is_left(
    stocked, monkeypatch
):
    clock = Clock()
    monkeypatch.setattr(attempts, "_monotonic", clock)
    att = start(new_a(stocked))
    FakePayPalClient.script("capture_order", paid_after(clock, 22, att))
    result = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert result.result == "pending"
    assert not FakePayPalClient.calls_to("get_capture")  # reconcile finishes it
    assert status_of(att) == AttemptStatus.CAPTURING


def test_the_capture_get_gets_what_is_left_of_the_budget(stocked, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(attempts, "_monotonic", clock)
    att = start(new_a(stocked))
    FakePayPalClient.script("capture_order", paid_after(clock, 10, att))
    FakePayPalClient.script("get_capture", capture_json(att, "CAPB"))
    assert attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW).result == "paid"
    (call,) = FakePayPalClient.calls_to("get_capture")
    assert call.kwargs["timeout"] == pytest.approx(15.0)


def test_already_captured_makes_no_further_paypal_call_in_the_request(stocked):
    from integrations.paypal import AlreadyCaptured

    att = start(new_a(stocked))
    FakePayPalClient.script(
        "capture_order", AlreadyCaptured("done", issue="ORDER_ALREADY_CAPTURED")
    )
    assert attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW).result == "pending"
    assert not FakePayPalClient.calls_to("get_order")
    assert not FakePayPalClient.calls_to("get_capture")


# --- 9. repeated creates ----------------------------------------------------------------------
def test_reconcile_gives_final_checks_a_share_of_every_run(stocked):
    for n in range(4):
        old = start(new_a(stocked, ip=f"ip-{n}", session=f"s-{n}", email=f"b{n}@example.test"))
        PaymentAttempt.objects.filter(pk=old.pk).update(created_at=timezone.now() - 5 * MINUTES)
    closed = start(new_a(stocked, ip="ip-closed", session="s-c", email="c@example.test"))
    PaymentAttempt.objects.filter(pk=closed.pk).update(
        status=AttemptStatus.VOIDED, finished_at=timezone.now() - 60 * MINUTES
    )
    FakePayPalClient.script_always(
        "get_order", lambda paypal_order_id: order_json(id=paypal_order_id, status="CREATED")
    )
    stats = reconcile.run_reconcile(limit=4)  # 4 // 4 = 1 reserved
    assert stats["attempts_checked"] == 4 and stats["final_checks"] == 1


# --- 13. the owner's note ---------------------------------------------------------------------
def test_the_owners_note_goes_to_paypal_and_is_repeated_unchanged(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(
        order, capture, D("55.90"), "cancel", actor=owner, note="  Sorry\nabout   this " + "x" * 300
    )
    old_enough(att)
    FakePayPalClient.script("refund_capture", refund_answer(capture, D("55.90")))
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90")))
    reconcile.run_reconcile()
    first, second = FakePayPalClient.calls_to("refund_capture")
    assert first.kwargs["note_to_payer"] == second.kwargs["note_to_payer"]
    assert first.kwargs["note_to_payer"].startswith("Sorry about this xxx")
    assert len(first.kwargs["note_to_payer"]) == 255


def test_without_a_note_the_default_text_is_sent(stocked, owner):
    order, capture = cancelling(stocked, owner)
    FakePayPalClient.script("refund_capture", refund_answer(capture, D("55.90")))
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90")))
    refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    (call,) = FakePayPalClient.calls_to("refund_capture")
    assert call.kwargs["note_to_payer"] == f"NR Gift Shop {order.number}"
