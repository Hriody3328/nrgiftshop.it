"""Attempts: create, capture, decline / pending / timeout paths, and the races (T09-T13, T21,
T22, T36, T40, T41, T47, T10-lite)."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import close_old_connections
from django.utils import timezone

from apps.orders import tokens
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.services import ledger
from apps.orders.services.review import flag_review
from apps.payments.errors import (
    AttemptConflict,
    AttemptRefused,
    PaymentDeclined,
    RestartRequired,
    ServiceUnavailable,
)
from apps.payments.hooks import has_payment_in_flight
from apps.payments.models import AttemptStatus, PaymentAttempt
from apps.payments.services import attempts, gate, reconcile
from apps.payments.services.attempts import Access
from apps.payments.tests.helpers import (
    approved_order,
    balance_order,
    capture_json,
    new_a,
    new_b,
    script_paid,
    start,
)
from integrations.paypal import AlreadyCaptured, Declined, NotApproved, ServerError, Timeout
from integrations.paypal.fake import (
    FakePayPalClient,
    completed_order,
    pending_capture,
)
from integrations.paypal.protocol import parse_capture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def fresh(obj):
    return type(obj).objects.get(pk=obj.pk)


# --- create --------------------------------------------------------------------------------
def test_create_fixes_the_amount_and_calls_paypal_once(stocked):
    order = new_a(stocked)
    paypal_id = attempts.create_attempt(order.number, "full", access=Access.VIEW)
    att = PaymentAttempt.objects.get(paypal_order_id=paypal_id)
    assert att.amount == order.total and att.status == AttemptStatus.CREATED
    assert att.seq == 1 and att.invoice_id == f"{order.number}-1" and att.currency == "EUR"
    assert att.expires_at <= order.expires_at and att.via_pay_token is False
    (call,) = FakePayPalClient.calls_to("create_order")
    kw = call.kwargs
    assert kw["amount"] == order.total and kw["custom_id"] == str(att.public_id)
    assert kw["request_id"] == str(uuid.uuid5(att.public_id, "create"))
    assert kw["locale"] == order.language and kw["invoice_id"] == att.invoice_id


def test_deposit_amount_and_balance_amount(owner, staff, stocked):
    b = new_b(stocked)
    assert start(b, "deposit").amount == b.deposit_amount
    c = balance_order(owner, staff, stocked)
    ledger.record_staff_payment(c, method="cash", amount=D("20.00"), actor=staff)
    assert start(c, "balance").amount == D("30.00")


def test_a_second_create_voids_the_previous_created_attempt_once_it_expired(stocked):
    order = new_a(stocked)
    first = start(order)
    PaymentAttempt.objects.filter(pk=first.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    second = start(order)
    assert fresh(first).status == AttemptStatus.VOIDED and second.seq == 2
    assert PaymentAttempt.objects.filter(order=order, status="created").count() == 1


def test_a_second_create_for_the_same_purpose_and_amount_reuses_the_live_attempt(stocked):
    order = new_a(stocked)
    first = start(order)
    again = attempts.create_attempt(order.number, "full", access=Access.VIEW)
    assert again == first.paypal_order_id
    assert len(FakePayPalClient.calls_to("create_order")) == 1  # no new PayPal order
    assert PaymentAttempt.objects.filter(order=order).count() == 1


def test_too_many_new_attempts_per_hour_are_refused(stocked):
    order = new_a(stocked)
    first = start(order)
    for n in range(attempts.MAX_ATTEMPTS_PER_HOUR - 1):  # 10 attempts in the last hour
        PaymentAttempt.objects.create(
            order=order, purpose="full", amount=first.amount, seq=10 + n,
            invoice_id=f"{order.number}-x{n}", status="voided",
            expires_at=timezone.now(),
        )  # fmt: skip
    PaymentAttempt.objects.filter(pk=first.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    with pytest.raises(AttemptRefused) as err:
        attempts.create_attempt(order.number, "full", access=Access.VIEW)
    assert err.value.code == "too_many_attempts"
    assert len(FakePayPalClient.calls_to("create_order")) == 1


@pytest.mark.parametrize(
    ("setup", "purpose", "code"),
    [
        ("new_a", "balance", "not_payable"),
        ("new_a", "deposit", "wrong_purpose"),
        ("review", "full", "review"),
        ("cancelling", "full", "not_payable"),
        ("confirmed_paid", "balance", "nothing_due"),
        ("closing", "full", "expired"),
        ("capturing", "full", "payment_in_progress"),
        ("confirmed", "full", "not_payable"),
    ],
)
def test_t41_purpose_rules_refuse_without_calling_paypal(
    owner, staff, stocked, setup, purpose, code
):
    if setup == "confirmed" or setup == "confirmed_paid":
        order = balance_order(owner, staff, stocked)
        if setup == "confirmed_paid":
            ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    else:
        order = new_a(stocked)
    if setup == "review":
        flag_review(order, "x")
    elif setup == "cancelling":
        Order.objects.filter(pk=order.pk).update(status="cancelling")
    elif setup == "closing":
        Order.objects.filter(pk=order.pk).update(expires_at=timezone.now() + timedelta(seconds=90))
    elif setup == "capturing":
        att = start(order)
        PaymentAttempt.objects.filter(pk=att.pk).update(status="capturing")
        FakePayPalClient.reset()
    with pytest.raises(AttemptRefused) as err:
        attempts.create_attempt(order.number, purpose, access=Access.VIEW)
    assert err.value.code == code and err.value.status == 409
    assert not FakePayPalClient.calls_to("create_order")


def test_unknown_purpose_is_refused(stocked):
    with pytest.raises(AttemptRefused):
        attempts.create_attempt(new_a(stocked).number, "everything", access=Access.VIEW)


def test_create_timeout_is_a_503_and_closes_the_attempt_so_a_retry_goes_through(stocked):
    order = new_a(stocked)
    FakePayPalClient.script("create_order", Timeout("slow"))
    with pytest.raises(ServiceUnavailable):
        attempts.create_attempt(order.number, "full", access=Access.VIEW)
    att = PaymentAttempt.objects.get(order=order)
    assert att.paypal_order_id is None
    assert (att.status, att.status_reason) == (AttemptStatus.FAILED, "create_failed")
    paypal_id = attempts.create_attempt(order.number, "full", access=Access.VIEW)  # at once
    assert PaymentAttempt.objects.get(order=order, status="created").paypal_order_id == paypal_id


def _unstarted(order: Order, age: timedelta) -> PaymentAttempt:
    """A `created` attempt still waiting for PayPal's create answer (no PayPal order id)."""
    return PaymentAttempt.objects.create(
        order=order, purpose="full", amount=order.total, seq=1,
        invoice_id=f"{order.number}-1", status="created",
        expires_at=timezone.now() + timedelta(hours=1), created_at=timezone.now() - age,
    )  # fmt: skip


def test_a_create_while_another_waits_for_paypal_is_busy_and_voids_nothing(stocked):
    """A burst of creates (double click, or someone holding the QR) must not void each other's
    attempt and burn the hourly cap (security round 2)."""
    order = new_a(stocked)
    waiting = _unstarted(order, timedelta(seconds=5))
    for _ in range(attempts.MAX_ATTEMPTS_PER_HOUR + 2):
        with pytest.raises(AttemptRefused) as err:
            attempts.create_attempt(order.number, "full", access=Access.VIEW)
        assert err.value.code == "payment_in_progress" and err.value.status == 409
    assert fresh(waiting).status == AttemptStatus.CREATED
    assert PaymentAttempt.objects.filter(order=order).count() == 1
    assert not FakePayPalClient.calls_to("create_order")


def test_an_unstarted_attempt_older_than_the_grace_is_replaced(stocked):
    order = new_a(stocked)
    stale = _unstarted(order, attempts.CREATE_GRACE + timedelta(seconds=1))
    paypal_id = attempts.create_attempt(order.number, "full", access=Access.VIEW)
    assert (fresh(stale).status, fresh(stale).status_reason) == ("voided", "replaced")
    assert PaymentAttempt.objects.get(order=order, status="created").paypal_order_id == paypal_id


def test_create_voided_meanwhile_is_a_conflict(stocked):
    order = new_a(stocked)

    def voided_while_paypal_runs(**kw):
        PaymentAttempt.objects.filter(order=order).update(status="voided")
        from integrations.paypal.fake import order_json

        return order_json(
            id="ORDV", amount=f"{kw['amount']:.2f}", custom_id=kw["custom_id"],
            invoice_id=kw["invoice_id"],
        )  # fmt: skip

    FakePayPalClient.script("create_order", voided_while_paypal_runs)
    with pytest.raises(AttemptConflict):
        attempts.create_attempt(order.number, "full", access=Access.VIEW)
    assert PaymentAttempt.objects.get(order=order).paypal_order_id is None


def test_create_with_an_unexpected_paypal_amount_fails_the_attempt(stocked):
    from integrations.paypal.fake import order_json

    order = new_a(stocked)
    FakePayPalClient.script("create_order", order_json(id="ORDX", amount="1.00", custom_id="no"))
    with pytest.raises(ServiceUnavailable):
        attempts.create_attempt(order.number, "full", access=Access.VIEW)
    assert PaymentAttempt.objects.get(order=order).status == AttemptStatus.FAILED


# --- capture: the happy paths ----------------------------------------------------------------
def test_a_full_capture_pays_confirms_and_uses_the_derived_request_id(stocked):
    order = new_a(stocked)
    att = start(order)
    script_paid(att)
    result = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert (result.result, result.order_number, result.balance_due) == ("paid", order.number, 0)
    assert fresh(order).status == "confirmed"
    att = fresh(att)
    assert att.status == AttemptStatus.CAPTURED and att.payment_id and att.capture_started_at
    (call,) = FakePayPalClient.calls_to("capture_order")
    assert call.kwargs["request_id"] == str(uuid.uuid5(att.public_id, "capture-0"))
    assert len(FakePayPalClient.calls_to("get_capture")) == 1  # the gate input is a GET by id
    assert Payment.objects.filter(order=order, method="paypal").count() == 1


def test_t09_capturing_twice_makes_one_row_and_one_paypal_call(stocked):
    att = start(new_a(stocked))
    script_paid(att)
    attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    again = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert again.result == "paid"
    assert Payment.objects.filter(method="paypal").count() == 1
    assert len(FakePayPalClient.calls_to("capture_order")) == 1


def test_t22_a_deposit_capture_is_partly_paid_and_the_order_stays_new(stocked):
    order = new_b(stocked)
    att = start(order, "deposit")
    script_paid(att)
    result = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert (
        result.result == "partly_paid" and result.balance_due == order.total - order.deposit_amount
    )
    order = fresh(order)
    assert order.status == "new"  # staff confirm a B order, plan-006 never does
    assert OrderEvent.objects.filter(order=order, type="deposit_received").exists()


def test_a_balance_capture_on_a_confirmed_order(owner, staff, stocked):
    order = balance_order(owner, staff, stocked)
    att = start(order, "balance")
    script_paid(att)
    result = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert result.result == "paid" and fresh(order).status == "confirmed"


def test_partial_balance_payment_is_partly_paid(owner, staff, stocked):
    order = balance_order(owner, staff, stocked)
    att = start(order, "balance")
    ledger.record_staff_payment(order, method="cash", amount=D("10.00"), actor=staff)
    with pytest.raises(RestartRequired):  # the amount moved: restart, PayPal never called
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert fresh(att).status == AttemptStatus.VOIDED
    assert not FakePayPalClient.calls_to("capture_order")
    att2 = start(order, "balance")
    assert att2.amount == D("40.00")


# --- capture: PayPal says something else ------------------------------------------------------
def test_t21_pending_is_not_confirmed_and_completed_later_is(stocked):
    order = new_a(stocked)
    att = start(order)
    pending = pending_capture(
        id="CAPP1", amount=f"{att.amount:.2f}", custom_id=str(att.public_id),
        order_id=att.paypal_order_id, invoice_id=att.invoice_id,
    )  # fmt: skip
    FakePayPalClient.script(
        "capture_order", completed_order(capture=pending, order_id=att.paypal_order_id)
    )
    FakePayPalClient.script("get_capture", pending)
    result = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert result.result == "pending" and result.balance_due == order.total
    att = fresh(att)
    assert att.status == AttemptStatus.PENDING and att.paypal_capture_id == "CAPP1"
    assert fresh(order).status == "new" and not Payment.objects.exists()
    assert has_payment_in_flight(order)
    # PayPal settles it later (webhook / reconcile re-fetch -> the gate)
    out = gate.record_capture(parse_capture(capture_json(att, "CAPP1")), attempt=att)
    assert out.recorded
    assert fresh(order).status == "confirmed"
    assert not has_payment_in_flight(order)


def test_t12_order_already_captured_is_recorded_through_get_order(stocked):
    order = new_a(stocked)
    att = start(order)
    FakePayPalClient.script(
        "capture_order", AlreadyCaptured("done", issue="ORDER_ALREADY_CAPTURED")
    )
    cap = capture_json(att, "CAPAC", order_id=None)
    # The request makes NO extra PayPal call: it answers `pending`, reconcile finishes it.
    result = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert result.result == "pending"
    assert not FakePayPalClient.calls_to("get_order")
    assert not FakePayPalClient.calls_to("get_capture")
    assert fresh(att).status == AttemptStatus.CAPTURING
    PaymentAttempt.objects.filter(pk=att.pk).update(
        capture_started_at=timezone.now() - timedelta(minutes=5)
    )
    FakePayPalClient.script_always(
        "get_order",
        completed_order(
            capture=cap, order_id=att.paypal_order_id, amount=f"{att.amount:.2f}",
            custom_id=str(att.public_id), invoice_id=att.invoice_id,
        ),
    )  # fmt: skip
    FakePayPalClient.script("get_capture", capture_json(att, "CAPAC"))
    reconcile.run_reconcile()
    assert fresh(att).status == AttemptStatus.CAPTURED
    assert Payment.objects.get(order=order).paypal_capture_id == "CAPAC"


def test_t13_instrument_declined_restarts_with_a_new_request_id(stocked):
    order = new_a(stocked)
    att = start(order)
    FakePayPalClient.script("capture_order", Declined("no", issue="INSTRUMENT_DECLINED"))
    with pytest.raises(PaymentDeclined) as err:
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert err.value.status == 402 and err.value.restart is True
    att = fresh(att)
    assert att.status == AttemptStatus.CREATED and att.capture_try == 1
    assert not has_payment_in_flight(order)
    script_paid(att)
    attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    ids = [c.kwargs["request_id"] for c in FakePayPalClient.calls_to("capture_order")]
    assert ids == [
        str(uuid.uuid5(att.public_id, "capture-0")),
        str(uuid.uuid5(att.public_id, "capture-1")),
    ]


def test_another_definite_decline_closes_the_attempt(stocked):
    att = start(new_a(stocked))
    FakePayPalClient.script("capture_order", Declined("no", issue="TRANSACTION_REFUSED"))
    with pytest.raises(PaymentDeclined) as err:
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert err.value.restart is False
    assert fresh(att).status == AttemptStatus.DECLINED


def test_not_approved_goes_back_to_created(stocked):
    att = start(new_a(stocked))
    FakePayPalClient.script("capture_order", NotApproved("no", issue="ORDER_NOT_APPROVED"))
    with pytest.raises(AttemptConflict) as err:
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert err.value.code == "not_approved"
    assert fresh(att).status == AttemptStatus.CREATED


@pytest.mark.parametrize("exc", [Timeout("slow"), ServerError("boom", status_code=502)])
def test_timeout_leaves_the_attempt_capturing_for_reconcile(stocked, exc):
    order = new_a(stocked)
    att = start(order)
    FakePayPalClient.script("capture_order", exc)
    result = attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert result.result == "pending"
    assert fresh(att).status == AttemptStatus.CAPTURING and has_payment_in_flight(order)
    assert not Payment.objects.exists()


def test_t11_resume_after_a_timeout_uses_the_same_request_id_and_one_row(stocked):
    order = new_a(stocked)
    att = start(order)
    FakePayPalClient.script("capture_order", Timeout("slow"))
    attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    PaymentAttempt.objects.filter(pk=att.pk).update(
        capture_started_at=timezone.now() - timedelta(minutes=5)  # past the live-request grace
    )
    script_paid(att)
    result = attempts.resume_capture(att.pk)
    assert result is not None and result.result == "paid"
    ids = {c.kwargs["request_id"] for c in FakePayPalClient.calls_to("capture_order")}
    assert len(ids) == 1  # the SAME id both times
    assert Payment.objects.filter(order=order).count() == 1


def test_resume_a_created_attempt_paypal_shows_approved(stocked):
    att = start(new_a(stocked))
    script_paid(att)
    result = attempts.resume_capture(att.pk)
    assert result is not None and result.result == "paid"
    assert attempts.resume_capture(att.pk) is None  # captured: nothing to resume


def test_finish_from_order_records_a_capture_made_outside_us(stocked):
    order = new_a(stocked)
    att = start(order)
    cap = capture_json(att, "CAPOUT", order_id=None)
    FakePayPalClient.script(
        "get_order",
        completed_order(
            capture=cap, order_id=att.paypal_order_id, amount=f"{att.amount:.2f}",
            custom_id=str(att.public_id), invoice_id=att.invoice_id,
        ),
    )  # fmt: skip
    FakePayPalClient.script("get_capture", capture_json(att, "CAPOUT"))
    result = attempts.finish_from_order(att.pk)
    assert result is not None and result.result == "paid"
    # not captured yet at PayPal -> nothing to do
    att2 = start(new_a(stocked, ip="ip-2"))
    FakePayPalClient.script("get_order", approved_order(att2))
    assert attempts.finish_from_order(att2.pk) is None


# --- T36 and friends -------------------------------------------------------------------------
@pytest.mark.parametrize("status", ["voided", "expired", "declined", "failed", "needs_owner"])
def test_t36_capture_on_a_closed_attempt_is_a_409_and_paypal_is_not_called(stocked, status):
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(status=status)
    with pytest.raises(AttemptConflict):
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert not FakePayPalClient.calls_to("capture_order")


def test_t36_capture_past_expires_at_expires_it_without_calling_paypal(stocked):
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    with pytest.raises(AttemptConflict) as err:
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert err.value.code == "expired" and fresh(att).status == AttemptStatus.EXPIRED
    assert not FakePayPalClient.calls_to("capture_order")


def test_capture_when_the_order_got_flagged_is_refused_and_voided(stocked):
    order = new_a(stocked)
    att = start(order)
    flag_review(order, "x")
    with pytest.raises(AttemptRefused) as err:
        attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    assert err.value.code == "review" and fresh(att).status == AttemptStatus.VOIDED


def test_unknown_paypal_order_id_is_404(stocked):
    from apps.payments.errors import OrderNotFound

    with pytest.raises(OrderNotFound):
        attempts.capture_attempt("NOSUCHORDER", access=Access.VIEW)


# --- T47 / A11 -------------------------------------------------------------------------------
def test_t47_a_session_view_grant_follows_the_rotated_token(stocked):
    order = new_a(stocked)
    order.refresh_from_db()
    assert order.access_token_hash  # guest order: placement issued a token
    session: dict = {}
    tokens.set_grant(session, order.pk, order.access_token_hash)
    att = start(order)
    script_paid(att)
    attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW, session=session)
    after = fresh(order)
    assert after.access_token_hash != order.access_token_hash  # the confirm mail rotated it
    assert tokens.has_grant(session, order.pk, after.access_token_hash, after.token_expires_at)


# --- T40, T10-lite ---------------------------------------------------------------------------
@pytest.mark.django_db(transaction=True)
def test_t40_no_transaction_is_open_during_any_paypal_call(stocked, shop_ready):
    # TransactionTestCase style: the fake raises TransactionOpenError on ANY open atomic block.
    order = new_a(stocked)
    att = start(order)
    script_paid(att)
    assert attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW).result == "paid"
    att2 = start(new_a(stocked, ip="ip-2"))
    FakePayPalClient.script("capture_order", Timeout("slow"))
    assert attempts.capture_attempt(att2.paypal_order_id, access=Access.VIEW).result == "pending"
    calls = {c.method for c in FakePayPalClient.calls}
    assert {"create_order", "capture_order", "get_capture"} <= calls


@pytest.mark.django_db(transaction=True)
def test_t10_lite_two_parallel_captures_make_one_payment_row(stocked, shop_ready):
    order = new_a(stocked)
    att = start(order)
    script_paid(att)

    def capture() -> str:
        close_old_connections()
        try:
            return attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW).result
        finally:
            from django.db import connection

            connection.close()

    with ThreadPoolExecutor(2) as pool:
        results = [f.result() for f in [pool.submit(capture), pool.submit(capture)]]
    assert Payment.objects.filter(order=order, method="paypal").count() == 1
    assert len(FakePayPalClient.calls_to("capture_order")) == 1
    assert "paid" in results and set(results) <= {"paid", "pending"}


def test_staff_cash_while_a_created_attempt_exists_is_allowed(owner, staff, stocked):
    order = balance_order(owner, staff, stocked)
    start(order, "balance")
    row = ledger.record_staff_payment(order, method="cash", amount=D("5.00"), actor=staff)
    assert row.pk


def test_a_created_attempt_about_to_expire_is_not_reused(stocked):
    order = new_a(stocked)
    first = start(order)
    PaymentAttempt.objects.filter(pk=first.pk).update(
        expires_at=timezone.now() + timedelta(seconds=30)
    )
    second_id = attempts.create_attempt(order.number, "full", access=Access.VIEW)
    assert second_id != first.paypal_order_id
    first.refresh_from_db()
    assert first.status == AttemptStatus.VOIDED


def test_resume_capture_leaves_a_capture_a_browser_just_started(stocked):
    att = start(new_a(stocked))
    PaymentAttempt.objects.filter(pk=att.pk).update(
        status=AttemptStatus.CAPTURING, capture_started_at=timezone.now()
    )
    assert attempts.resume_capture(att.pk) is None
    assert not FakePayPalClient.calls_to("capture_order")
