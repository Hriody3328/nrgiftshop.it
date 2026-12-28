"""Reconcile (S15, A2, A5, A6, A8): T10, T11, T39, T49, T51."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import close_old_connections, connection
from django.utils import timezone

from apps.orders import hooks as order_hooks
from apps.orders.models import Order, Payment
from apps.orders.services import lifecycle
from apps.payments.errors import PaymentsError
from apps.payments.models import AttemptStatus, PaymentAttempt, RefundAttempt, RefundStatus
from apps.payments.services import attempts, reconcile, refunds, webhooks
from apps.payments.services.attempts import Access
from apps.payments.tests.helpers import approved_order, capture_json, new_a, script_paid, start
from apps.payments.tests.wp4_helpers import (
    alerts,
    deliver,
    paid_a_order,
    refund_answer,
)
from integrations.paypal import NotFound, Timeout
from integrations.paypal.fake import (
    FakePayPalClient,
    completed_order,
    order_json,
    pending_capture,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def aged(att: PaymentAttempt, **ago: timedelta) -> PaymentAttempt:
    """Move attempt timestamps into the past (`created_at=timedelta(...)`)."""
    now = timezone.now()
    PaymentAttempt.objects.filter(pk=att.pk).update(**{k: now - v for k, v in ago.items()})
    att.refresh_from_db()
    return att


def fresh(stocked, **kw) -> PaymentAttempt:
    """A `created` attempt old enough for reconcile to look at."""
    return aged(start(new_a(stocked, **kw)), created_at=timedelta(minutes=5))


def status_of(att: PaymentAttempt) -> str:
    att.refresh_from_db()
    return att.status


def order_calls() -> int:
    return len(FakePayPalClient.calls_to("get_order"))


# --- `created` ---------------------------------------------------------------------------------
def test_t49_browser_closed_after_approval_is_captured_with_the_stable_request_id(stocked):
    att = fresh(stocked)
    FakePayPalClient.script("get_order", approved_order(att))
    script_paid(att)
    stats = reconcile.run_reconcile()
    assert stats["captured"] == 1 and stats["errors"] == 0
    assert status_of(att) == AttemptStatus.CAPTURED
    assert Order.objects.get(pk=att.order_id).status == "confirmed"
    assert Payment.objects.filter(order_id=att.order_id, method="paypal").count() == 1
    [call] = FakePayPalClient.calls_to("capture_order")
    assert call.kwargs["request_id"] == str(uuid.uuid5(att.public_id, "capture-0"))


def test_a_young_created_attempt_is_left_to_the_customer(stocked):
    att = start(new_a(stocked))
    reconcile.run_reconcile()
    assert order_calls() == 0 and status_of(att) == AttemptStatus.CREATED


def test_t39_created_without_a_paypal_order_expires_after_ten_minutes(stocked):
    att = aged(start(new_a(stocked)), created_at=timedelta(minutes=5))
    PaymentAttempt.objects.filter(pk=att.pk).update(paypal_order_id=None)
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CREATED
    aged(att, created_at=timedelta(minutes=11))
    stats = reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.EXPIRED and stats["expired"] == 1
    assert order_calls() == 0


@pytest.mark.parametrize("case", ["voided", "404", "past_expiry"])
def test_t39_created_attempts_that_cannot_be_paid_expire(stocked, case):
    att = fresh(stocked)
    if case == "voided":
        FakePayPalClient.script("get_order", order_json(id=att.paypal_order_id, status="VOIDED"))
    elif case == "404":
        FakePayPalClient.script("get_order", NotFound("gone", status_code=404))
    else:
        aged(att, expires_at=timedelta(minutes=1))
        FakePayPalClient.script(
            "get_order", order_json(id=att.paypal_order_id, status="PAYER_ACTION_REQUIRED")
        )
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.EXPIRED


def test_a_live_created_attempt_is_left_alone(stocked):
    att = fresh(stocked)
    FakePayPalClient.script("get_order", order_json(id=att.paypal_order_id, status="CREATED"))
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CREATED and order_calls() == 1
    assert att.last_checked_at is not None


def test_approved_but_no_longer_payable_is_voided_without_a_capture(stocked):
    att = fresh(stocked)
    Order.objects.filter(pk=att.order_id).update(status="rejected")
    FakePayPalClient.script("get_order", approved_order(att))
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.VOIDED
    assert not FakePayPalClient.calls_to("capture_order")


def test_created_attempt_whose_order_is_already_completed_goes_through_the_gate(stocked):
    att = fresh(stocked)
    done = completed_order(
        order_id=att.paypal_order_id,
        capture_id="CAPC",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
    )
    FakePayPalClient.script_always("get_order", done)
    FakePayPalClient.script("get_capture", capture_json(att, "CAPC"))
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURED
    assert Payment.objects.get(paypal_capture_id="CAPC").amount == att.amount


# --- `capturing` -------------------------------------------------------------------------------
def test_t11_timeout_then_reconcile_repeats_the_same_request_id_and_writes_one_row(stocked):
    att = start(new_a(stocked))
    FakePayPalClient.script("capture_order", Timeout("slow"))
    assert attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW).result == "pending"
    assert status_of(att) == AttemptStatus.CAPTURING
    aged(att, capture_started_at=timedelta(minutes=5))  # past the 90 s grace of a live request
    FakePayPalClient.script("get_order", approved_order(att))
    script_paid(att)
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURED
    first, second = FakePayPalClient.calls_to("capture_order")
    assert first.kwargs["request_id"] == second.kwargs["request_id"]
    assert Payment.objects.filter(order_id=att.order_id, method="paypal").count() == 1
    att.refresh_from_db()
    assert att.check_count == 1


def capturing_attempt(stocked, **ago) -> PaymentAttempt:
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=AttemptStatus.CAPTURING,
        capture_started_at=timezone.now() - ago.get("started", timedelta(minutes=5)),
    )
    att.refresh_from_db()
    return att


def test_capturing_with_a_completed_order_is_finished_by_the_gate(stocked):
    att = capturing_attempt(stocked)
    done = completed_order(
        order_id=att.paypal_order_id,
        capture_id="CAPC",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
    )
    FakePayPalClient.script_always("get_order", done)
    FakePayPalClient.script("get_capture", capture_json(att, "CAPC"))
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURED


def test_t39_capturing_not_approved_goes_back_to_created_with_a_new_try(stocked):
    att = capturing_attempt(stocked)
    FakePayPalClient.script("get_order", order_json(id=att.paypal_order_id, status="CREATED"))
    stats = reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CREATED and stats["reopened"] == 1
    assert att.capture_try == 1
    assert not FakePayPalClient.calls_to("capture_order")


def test_t39_capturing_for_over_30_minutes_with_no_capture_fails_and_alerts(stocked):
    att = capturing_attempt(stocked, started=timedelta(minutes=31))
    FakePayPalClient.script("get_order", approved_order(att))
    stats = reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.FAILED and stats["failed"] == 1
    assert alerts("stuck for over 30 minutes") >= 1
    assert not FakePayPalClient.calls_to("capture_order")


def test_capturing_is_resumed_at_most_three_times(stocked):
    att = capturing_attempt(stocked)
    PaymentAttempt.objects.filter(pk=att.pk).update(check_count=3)
    FakePayPalClient.script("get_order", approved_order(att))
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURING
    assert not FakePayPalClient.calls_to("capture_order")


def test_a_paypal_error_changes_nothing_and_does_not_stop_the_run(stocked):
    att = capturing_attempt(stocked)
    other = fresh(stocked, ip="ip-2")
    FakePayPalClient.script("get_order", Timeout("slow"), order_json(id=other.paypal_order_id))
    stats = reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURING
    assert stats["errors"] == 1 and stats["attempts_checked"] == 2


# --- `pending` ---------------------------------------------------------------------------------
def pending_attempt(stocked, **ago) -> PaymentAttempt:
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=AttemptStatus.PENDING,
        paypal_capture_id="CAPP",
        capture_started_at=timezone.now() - ago.get("started", timedelta(minutes=10)),
    )
    att.refresh_from_db()
    return att


def test_pending_that_completes_is_recorded(stocked):
    att = pending_attempt(stocked)
    FakePayPalClient.script("get_capture", capture_json(att, "CAPP"))
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.CAPTURED
    assert Payment.objects.filter(paypal_capture_id="CAPP").count() == 1


def test_t39_pending_over_a_day_flags_the_order_once(stocked):
    att = pending_attempt(stocked, started=timedelta(hours=25))
    still = pending_capture(
        id="CAPP",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        order_id=att.paypal_order_id,
    )
    FakePayPalClient.script_always("get_capture", still)
    reconcile.run_reconcile()
    reconcile.run_reconcile()
    order = Order.objects.get(pk=att.order_id)
    assert order.needs_review and order.review_reason == "payment_pending_long"
    assert status_of(att) == AttemptStatus.PENDING
    assert alerts("still shows a payment as pending") == 1


def test_a_pending_attempt_declined_by_paypal_is_closed(stocked):
    att = pending_attempt(stocked)
    from integrations.paypal.fake import declined_capture

    FakePayPalClient.script(
        "get_capture",
        declined_capture(id="CAPP", amount=f"{att.amount:.2f}", order_id=att.paypal_order_id),
    )
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.DECLINED


def test_a_declined_capture_is_an_answer_not_an_error(stocked):
    """PayPal keeps showing the DECLINED capture of a closed attempt (sandbox, 2026-12-28)."""
    from integrations.paypal.fake import declined_capture

    att = closed(stocked, AttemptStatus.DECLINED)
    done = completed_order(
        order_id=att.paypal_order_id,
        capture_id="CAPNO",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
    )
    done["purchase_units"][0]["payments"]["captures"][0]["status"] = "DECLINED"
    FakePayPalClient.script_always("get_order", done)
    FakePayPalClient.script(
        "get_capture",
        declined_capture(id="CAPNO", amount=f"{att.amount:.2f}", order_id=att.paypal_order_id),
    )
    stats = reconcile.run_reconcile()
    assert stats["final_checks"] == 1
    assert stats["declined"] == 1 and stats["errors"] == 0 and stats["late_captures"] == 0
    assert status_of(att) == AttemptStatus.DECLINED
    assert not Payment.objects.filter(order_id=att.order_id).exists()


# --- A2 final check ----------------------------------------------------------------------------
def closed(stocked, status=AttemptStatus.VOIDED, **ago) -> PaymentAttempt:
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=status, finished_at=timezone.now() - ago.get("finished", timedelta(hours=1))
    )
    att.refresh_from_db()
    return att


@pytest.mark.parametrize("status", ["declined", "voided", "expired", "failed"])
def test_a2_a_capture_found_for_a_closed_attempt_is_recorded_and_flagged(stocked, status):
    att = closed(stocked, status)
    done = completed_order(
        order_id=att.paypal_order_id,
        capture_id="CAPLATE",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
    )
    FakePayPalClient.script_always("get_order", done)
    FakePayPalClient.script("get_capture", capture_json(att, "CAPLATE"))
    stats = reconcile.run_reconcile()
    assert stats["final_checks"] == 1 and stats["late_captures"] == 1
    order = Order.objects.get(pk=att.order_id)
    assert order.needs_review and order.status == "new"  # the gate flagged it first (S4)
    assert Payment.objects.filter(paypal_capture_id="CAPLATE").count() == 1
    att.refresh_from_db()
    assert att.final_check_at is not None and att.status == AttemptStatus.CAPTURED


def test_a2_checks_at_most_every_30_minutes_and_only_for_72_hours(stocked):
    att = closed(stocked)
    FakePayPalClient.script_always("get_order", order_json(id=att.paypal_order_id))
    reconcile.run_reconcile()
    assert order_calls() == 1
    reconcile.run_reconcile()
    assert order_calls() == 1  # checked a moment ago
    aged(att, final_check_at=timedelta(minutes=31))
    reconcile.run_reconcile()
    assert order_calls() == 2
    aged(att, final_check_at=timedelta(minutes=31), finished_at=timedelta(hours=73))
    reconcile.run_reconcile()
    assert order_calls() == 2  # too old


# --- refund attempts (T49, T28, T39) -----------------------------------------------------------
def old_enough(att: RefundAttempt) -> None:
    """Past the 90 s grace in which the owner's own request may still be running."""
    RefundAttempt.objects.filter(pk=att.pk).update(
        first_call_at=timezone.now() - timedelta(minutes=5),
        created_at=timezone.now() - timedelta(minutes=5),
    )


def cancelling_with_pending_refund(stocked, owner, *, known_id: bool):
    order, capture, _ = paid_a_order(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    if known_id:
        FakePayPalClient.script("refund_capture", refund_answer(capture, D("55.90")))
        FakePayPalClient.script("get_refund", Timeout("slow"))
    else:
        FakePayPalClient.script("refund_capture", Timeout("slow"))
    att = refunds.start_refund(order, capture, D("55.90"), "cancel", actor=owner)
    assert att.status == RefundStatus.PENDING
    old_enough(att)
    return order, capture, att


def test_t49_pending_refund_with_an_id_is_finished(stocked, owner):
    order, capture, att = cancelling_with_pending_refund(stocked, owner, known_id=True)
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90")))
    stats = reconcile.run_reconcile()
    assert stats["refunds_finished"] == 1
    att.refresh_from_db()
    assert att.status == RefundStatus.COMPLETED
    assert Order.objects.get(pk=order.pk).status == "cancelled"
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1


def test_t28_refund_without_an_id_is_repeated_inside_the_window(stocked, owner):
    _order, capture, att = cancelling_with_pending_refund(stocked, owner, known_id=False)
    FakePayPalClient.script("refund_capture", refund_answer(capture, D("55.90")))
    FakePayPalClient.script("get_refund", refund_answer(capture, D("55.90")))
    reconcile.run_reconcile()
    att.refresh_from_db()
    assert att.status == RefundStatus.COMPLETED
    first, second = FakePayPalClient.calls_to("refund_capture")
    assert first.kwargs["request_id"] == second.kwargs["request_id"] == str(att.request_id)


def test_t28_refund_outside_the_window_is_unknown_and_never_repeated(stocked, owner):
    _order, _capture, att = cancelling_with_pending_refund(stocked, owner, known_id=False)
    RefundAttempt.objects.filter(pk=att.pk).update(
        first_call_at=timezone.now() - timedelta(hours=2)
    )
    reconcile.run_reconcile()
    att.refresh_from_db()
    assert att.status == RefundStatus.UNKNOWN
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1
    assert alerts("Check the PayPal dashboard") >= 1


def test_t39_refund_pending_over_a_day_is_flagged_once(stocked, owner):
    order, capture, att = cancelling_with_pending_refund(stocked, owner, known_id=True)
    aged_at = timezone.now() - timedelta(hours=25)
    RefundAttempt.objects.filter(pk=att.pk).update(created_at=aged_at)
    FakePayPalClient.script_always(
        "get_refund", refund_answer(capture, D("55.90"), status="PENDING")
    )
    reconcile.run_reconcile()
    reconcile.run_reconcile()
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "refund_pending_long"
    assert alerts("still pending at PayPal") == 1


# --- budgets and order (T51) -------------------------------------------------------------------
def three_pending_refunds(stocked):
    order, capture, _ = paid_a_order(stocked)
    made = []
    for n in range(3):
        made.append(
            RefundAttempt.objects.create(
                order=order,
                capture=capture,
                amount=D("1.00"),
                reason="correction",
                paypal_refund_id=f"R{n}",
                created_at=timezone.now() - timedelta(minutes=30 - n),
            )
        )
    FakePayPalClient.script_always(
        "get_refund",
        lambda refund_id: refund_answer(capture, D("1.00"), status="PENDING", rid=refund_id),
    )
    return made


def test_t51_the_item_limit_and_oldest_first(stocked):
    three_pending_refunds(stocked)
    stats = reconcile.run_reconcile(limit=2)
    assert stats["refunds_checked"] == 2
    asked = [c.kwargs["refund_id"] for c in FakePayPalClient.calls_to("get_refund")]
    assert asked == ["R0", "R1"]


def test_t51_the_time_budget_stops_the_run(stocked):
    three_pending_refunds(stocked)
    stats = reconcile.run_reconcile(budget_seconds=0)
    assert stats["refunds_checked"] == 0 and not FakePayPalClient.calls_to("get_refund")


def test_t51_attempts_are_limited_too_and_capturing_goes_first(stocked):
    older = fresh(stocked)
    second = start(new_a(stocked, ip="ip-2"))
    PaymentAttempt.objects.filter(pk=second.pk).update(
        status=AttemptStatus.CAPTURING, capture_started_at=timezone.now() - timedelta(minutes=5)
    )
    FakePayPalClient.script_always(
        "get_order", lambda paypal_order_id: order_json(id=paypal_order_id, status="CREATED")
    )
    stats = reconcile.run_reconcile(limit=1)
    assert stats["attempts_checked"] == 1
    assert (
        FakePayPalClient.calls_to("get_order")[0].kwargs["paypal_order_id"]
        == second.paypal_order_id
    )
    assert status_of(older) == AttemptStatus.CREATED


# --- T10 in full: capture endpoint + webhook + reconcile in parallel ---------------------------
@pytest.mark.django_db(transaction=True)
def test_t10_capture_webhook_and_reconcile_in_parallel_make_one_row(stocked, shop_ready):
    att = fresh(stocked)
    done = completed_order(
        order_id=att.paypal_order_id,
        capture_id="CAPT",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
    )
    FakePayPalClient.script_always("get_capture", capture_json(att, "CAPT"))
    FakePayPalClient.script_always("capture_order", done)
    FakePayPalClient.script_always("get_order", approved_order(att))
    deliver("PAYMENT.CAPTURE.COMPLETED", {"id": "CAPT"})
    barrier = threading.Barrier(3)
    errors: list[BaseException] = []

    def job(work):
        def go():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                work()
            except PaymentsError:
                pass  # a refused / closed answer is fine: the point is the ledger
            except BaseException as exc:
                errors.append(exc)
            finally:
                connection.close()

        return go

    works = [
        lambda: attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW),
        lambda: webhooks.process_due_events(),
        lambda: reconcile.run_reconcile(),
    ]
    with ThreadPoolExecutor(3) as pool:
        for future in [pool.submit(job(w)) for w in works]:
            future.result()
    assert not errors, errors
    assert Payment.objects.filter(order_id=att.order_id, method="paypal").count() == 1
    assert status_of(att) == AttemptStatus.CAPTURED
    assert Order.objects.get(pk=att.order_id).status == "confirmed"


def test_hooks_fire_again_when_reconcile_closes_an_attempt(stocked):
    """A closing attempt re-fires on_ledger_changed (S15): a waiting cancel can then finish."""
    seen: list[int] = []
    saved = order_hooks.registered_hooks()
    order_hooks.register_on_ledger_changed(lambda order: seen.append(order.pk))
    try:
        att = aged(start(new_a(stocked)), created_at=timedelta(minutes=11))
        PaymentAttempt.objects.filter(pk=att.pk).update(paypal_order_id=None)
        reconcile.run_reconcile()
    finally:
        order_hooks.restore_hooks(saved)
    assert att.order_id in seen


# --- fix round 2 -------------------------------------------------------------------------------
def test_an_unverified_capture_is_rechecked_and_booked_by_the_final_check(stocked):
    att = capturing_attempt(stocked, started=timedelta(minutes=31))
    done = completed_order(
        order_id=att.paypal_order_id,
        capture_id="CAPU",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
    )
    FakePayPalClient.script_always("get_order", done)
    FakePayPalClient.script("get_capture", Timeout("slow"), Timeout("slow"))  # check + final check
    reconcile.run_reconcile()
    assert status_of(att) == AttemptStatus.NEEDS_OWNER
    assert att.status_reason == "payment_unverified"
    assert Order.objects.get(pk=att.order_id).needs_review
    assert not Payment.objects.filter(paypal_capture_id="CAPU").exists()
    FakePayPalClient.script("get_capture", capture_json(att, "CAPU"))
    aged(att, final_check_at=timedelta(minutes=31))
    stats = reconcile.run_reconcile()  # PayPal is healthy now
    assert stats["late_captures"] == 1
    assert Payment.objects.filter(paypal_capture_id="CAPU").count() == 1
    assert status_of(att) == AttemptStatus.CAPTURED
    reconcile.run_reconcile()
    assert Payment.objects.filter(paypal_capture_id="CAPU").count() == 1


def test_reconcile_does_not_recapture_a_declined_instrument(stocked):
    att = fresh(stocked)
    PaymentAttempt.objects.filter(pk=att.pk).update(status_reason="instrument_declined")
    FakePayPalClient.script("get_order", approved_order(att))
    stats = reconcile.run_reconcile()
    assert stats["captured"] == 0 and not FakePayPalClient.calls_to("capture_order")
    assert status_of(att) == AttemptStatus.CREATED
