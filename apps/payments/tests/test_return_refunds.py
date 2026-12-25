"""plan-012 A4: the PayPal parts of a return refund, through the real gate with the fake PayPal
client. A part is completed only by a refund the gate booked (D0006); the sync never breaks the
gate. Transactional: `refund_return` refuses to run inside a transaction."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import transaction
from django.utils import timezone

from apps.notify.models import NotificationOutbox
from apps.orders import owner_selectors
from apps.orders.errors import (
    PaymentInFlight,
    PaymentRefused,
    PermissionDeniedError,
    ValidationFailed,
)
from apps.orders.models import (
    CustomerReturn,
    Order,
    OrderEvent,
    Payment,
    ReturnLineCost,
    ReturnRefund,
)
from apps.orders.pin import pin_for
from apps.orders.selectors import balance
from apps.orders.services import lifecycle, returns_refund
from apps.orders.tests.return_helpers import received_return
from apps.orders.tests.test_races import run_threads
from apps.payments import selectors
from apps.payments.models import RefundAttempt, RefundStatus
from apps.payments.services import (
    attempts,
    gate,
    reconcile,
    refunds,
    return_refunds,
    sweep,
    webhooks,
)
from apps.payments.services.attempts import Access
from apps.payments.tests.helpers import new_a, new_b, script_paid, start
from apps.payments.tests.wp4_helpers import (
    alerts_titled,
    deliver,
    refund_answer,
    script_refund,
)
from apps.shop.models import CapKind, CapZone
from integrations.paypal import PayPalError, Timeout
from integrations.paypal.fake import FakePayPalClient, refund_json

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_ready")]
D = Decimal


def _capture(order: Order, purpose: str) -> Payment:
    att = start(order, purpose)
    script_paid(att)
    attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    order.refresh_from_db()
    return Payment.objects.get(order=order, kind="payment", method="paypal")


@pytest.fixture
def paid(stocked, owner, staff):
    """A delivered pickup order (2 x 25.00) paid in full through PayPal."""
    order = new_a(stocked, delivery="pickup")
    capture = _capture(order, "full")
    lifecycle.ready(order, actor=staff)
    order.refresh_from_db()
    lifecycle.deliver(order, actor=staff, pin=pin_for(order.pk, order.pin_version))
    order.refresh_from_db()
    return order, capture


@pytest.fixture
def mixed(stocked, owner, staff):
    """A delivered pickup order: deposit through PayPal, the rest in cash."""
    order = new_b(stocked)
    capture = _capture(order, "deposit")
    lifecycle.confirm_b(order, actor=staff)
    order.refresh_from_db()
    lifecycle.ready(order, actor=staff)
    order.refresh_from_db()
    lifecycle.collect_and_deliver(
        order,
        actor=staff,
        method="cash",
        amount=balance(order).balance,
        pin=pin_for(order.pk, order.pin_version),
    )
    order.refresh_from_db()
    cash = Payment.objects.get(order=order, kind="payment", method="cash")
    return order, capture, cash


def data(ret: CustomerReturn, alloc: dict[int, Decimal], **kw) -> return_refunds.ReturnRefundInput:
    ret.refresh_from_db()
    values = {
        "total": sum(alloc.values(), D("0")),
        "shipping": False,
        "allocations": alloc,
        "expected_paid": balance(ret.order).paid,
        "expected_goods_value": ret.goods_value,
        "form_key": uuid.uuid4(),
    }
    values.update(kw)
    return return_refunds.ReturnRefundInput(**values)


def paypal_part(ret: CustomerReturn) -> ReturnRefund:
    return ret.refund_parts.get(kind="paypal")


def state(ret: CustomerReturn) -> tuple[str, str]:
    ret.refresh_from_db()
    return ret.status, paypal_part(ret).status


def mails(template: str) -> int:
    return NotificationOutbox.objects.filter(template=template).count()


def events(order: Order, **kw) -> int:
    return OrderEvent.objects.filter(order=order, **kw).count()


def webhook(rid: str, capture: Payment, amount, event_id: str = "WH-1", **kw) -> None:
    FakePayPalClient.script("get_refund", refund_answer(capture, amount, rid=rid, **kw))
    deliver("PAYMENT.CAPTURE.REFUNDED", refund_json(id=rid), event_id, resource_type="refund")
    webhooks.process_due_events()


def send(paid_order, owner, qty: int = 1, **script) -> tuple[CustomerReturn, Payment]:
    """A received return of a PayPal order, refunded with the given PayPal answer."""
    order, capture = paid_order
    ret = received_return(order, owner, qty=qty)
    amount = D("25.00") * qty
    if "raises" in script:
        FakePayPalClient.script("refund_capture", script["raises"])
    else:
        script_refund(capture, amount, **script)
    return_refunds.refund_return(ret.pk, actor=owner, data=data(ret, {capture.pk: amount}))
    ret.refresh_from_db()
    return ret, capture


def refusal() -> PayPalError:
    return PayPalError("no", status_code=422, issue="PERMISSION_DENIED")


# --- the money ---------------------------------------------------------------------------------
def test_mixed_order_cash_at_once_paypal_only_after_the_gate(mixed, owner):
    order, capture, cash = mixed
    ret = received_return(order, owner, qty=2)
    rows = selectors.return_refund_rows(order.pk)
    alloc = selectors.propose(rows, ret.goods_value)
    assert list(alloc) == [capture.pk, cash.pk] and alloc[capture.pk] == capture.amount
    script_refund(capture, capture.amount)
    out = return_refunds.refund_return(ret.pk, actor=owner, data=data(ret, alloc))
    assert out == return_refunds.ReturnRefundOutcome(completed=1)
    part = paypal_part(ret)
    assert state(ret) == ("refunded", "completed") and part.refund_payment.paypal_refund_id
    order.refresh_from_db()
    assert order.status == "returned" and balance(order).balance == 0
    assert mails("order_return_refunded") == 1 and mails("order_refunded") == 0
    assert refunds.refundable(capture) == 0 and selectors.return_refund_rows(order.pk) == []


def test_partial_return_leaves_the_order_partially_returned(paid, owner):
    ret, _capture = send(paid, owner)
    order = Order.objects.get(pk=ret.order_id)
    assert state(ret) == ("refunded", "completed")
    assert order.status == "partially_returned" and balance(order).balance == 0


def test_pending_then_webhook_completed(paid, owner):
    ret, capture = send(paid, owner, status="PENDING")
    assert state(ret) == ("refunding", "pending")
    assert not Payment.objects.filter(kind="refund").exists()
    webhook("REF1", capture, D("25.00"))
    assert state(ret) == ("refunded", "completed")
    assert mails("order_return_refunded") == 1 and mails("order_refunded") == 0


def test_failed_then_send_again(paid, owner):
    ret, capture = send(paid, owner, status="FAILED")
    assert state(ret) == ("refunding", "failed")
    script_refund(capture, D("25.00"), rid="REF2")
    attempt = return_refunds.retry_return_part(paypal_part(ret).pk, actor=owner)
    assert attempt.status == RefundStatus.COMPLETED and state(ret) == ("refunded", "completed")
    assert RefundAttempt.objects.filter(return_part=paypal_part(ret)).count() == 2


def test_failed_then_drop_closes_or_refunds(mixed, owner):
    order, capture, cash = mixed
    ret = received_return(order, owner, qty=2)
    alloc = {capture.pk: capture.amount, cash.pk: cash.amount}
    FakePayPalClient.script("refund_capture", refusal())
    out = return_refunds.refund_return(ret.pk, actor=owner, data=data(ret, alloc))
    assert out.failed == 1 and state(ret) == ("refunding", "failed")
    returns_refund.drop_paypal_part(paypal_part(ret).pk, actor=owner, reason="dispute")
    assert state(ret) == ("refunded", "dropped")  # the cash part was given back


def test_staff_cannot_send_again(paid, owner, staff):
    ret, _capture = send(paid, owner, status="FAILED")
    with pytest.raises(PermissionDeniedError):
        return_refunds.retry_return_part(paypal_part(ret).pk, actor=staff)
    assert state(ret) == ("refunding", "failed")


def test_double_send_again_is_in_flight(paid, owner):
    ret, _capture = send(paid, owner, raises=refusal())
    FakePayPalClient.script("refund_capture", Timeout("slow"))
    first = return_refunds.retry_return_part(paypal_part(ret).pk, actor=owner)
    assert first.status == RefundStatus.PENDING and state(ret) == ("refunding", "pending")
    with pytest.raises(PaymentInFlight):
        return_refunds.retry_return_part(paypal_part(ret).pk, actor=owner)
    assert len(FakePayPalClient.calls_to("refund_capture")) == 2


def test_not_sent_part_is_failed_and_can_be_sent_again(paid, owner, monkeypatch):
    order, capture = paid
    ret = received_return(order, owner, qty=1)

    def refuse(*a, **kw):
        raise PaymentRefused("no")

    with monkeypatch.context() as m:
        m.setattr(refunds, "claim_paypal_part", refuse)
        out = return_refunds.refund_return(
            ret.pk, actor=owner, data=data(ret, {capture.pk: D("25.00")})
        )
    assert out == return_refunds.ReturnRefundOutcome(not_sent=1)
    assert state(ret) == ("refunding", "failed")
    assert not FakePayPalClient.calls_to("refund_capture")
    script_refund(capture, D("25.00"))
    return_refunds.retry_return_part(paypal_part(ret).pk, actor=owner)
    assert state(ret) == ("refunded", "completed")


# --- the two late sequences of review 1 --------------------------------------------------------
def test_b1_a_released_attempt_that_completes_late_is_booked_and_flagged(paid, owner):
    ret, capture = send(paid, owner, raises=Timeout("slow"))
    first = RefundAttempt.objects.get()
    refunds.give_up(first.pk)
    assert state(ret) == ("refunding", "pending")  # unknown holds the part
    refunds.release_unknown_refund(first.pk, actor=owner)
    assert state(ret) == ("refunding", "failed")
    script_refund(capture, D("25.00"), rid="REF2")
    return_refunds.retry_return_part(paypal_part(ret).pk, actor=owner)
    assert state(ret) == ("refunded", "completed")
    linked = paypal_part(ret).refund_payment_id

    webhook("REF1", capture, D("25.00"), custom_id=str(first.request_id))

    first.refresh_from_db()
    assert first.status == RefundStatus.COMPLETED
    assert Payment.objects.filter(kind="refund").count() == 2
    assert state(ret) == ("refunded", "completed")
    assert paypal_part(ret).refund_payment_id == linked
    order = Order.objects.get(pk=ret.order_id)
    assert order.needs_review
    assert events(order, reason="return_double_refund") == 1
    assert alerts_titled("Return refunded twice") == 1
    with transaction.atomic():  # idempotent
        return_refunds.sync_return_parts(order)
    assert events(order, reason="return_double_refund") == 1


def test_b2_completed_after_a_drop_is_booked_and_linked_only(paid, owner):
    ret, capture = send(paid, owner, raises=refusal())
    first = RefundAttempt.objects.get()
    returns_refund.drop_paypal_part(paypal_part(ret).pk, actor=owner, reason="refused")
    assert state(ret) == ("closed", "dropped")

    webhook("REF1", capture, D("25.00"), custom_id=str(first.request_id))

    assert state(ret) == ("closed", "completed")
    assert paypal_part(ret).refund_payment.paypal_refund_id == "REF1"
    order = Order.objects.get(pk=ret.order_id)
    assert events(order, type="return_refund_late") == 1
    assert alerts_titled("Return refunded late") == 1


# --- the sync never breaks the gate ------------------------------------------------------------
def _raise(*a, **kw):
    raise RuntimeError("boom")


def _break_the_return(locked, part_id, **kw):
    """A state only the deferred return check refuses: refunded with a pending part."""
    CustomerReturn.objects.filter(refund_parts__pk=part_id).update(status="refunded")


@pytest.mark.parametrize("broken", [_raise, _break_the_return])
def test_a_failing_sync_keeps_the_gate_rows_and_reconcile_settles(paid, owner, monkeypatch, broken):
    with monkeypatch.context() as m:
        m.setattr(returns_refund, "settle_paypal_part", broken)
        ret, _capture = send(paid, owner)
    assert Payment.objects.filter(kind="refund").count() == 1
    assert RefundAttempt.objects.get().status == RefundStatus.COMPLETED
    assert state(ret) == ("refunding", "pending")
    assert alerts_titled("Return refund needs a look") == 1
    stats = reconcile.run_reconcile()
    assert stats["returns_synced"] == 1 and state(ret) == ("refunded", "completed")


def test_resync_alerts_once_about_unsent_parts_and_unreceived_returns(paid, owner, staff):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    d = data(ret, {capture.pk: D("25.00")})
    returns_refund.start_return_refund(  # the plan only: nothing is sent
        ret.pk,
        actor=owner,
        total=d.total,
        shipping=False,
        allocations=d.allocations,
        expected_paid=d.expected_paid,
        expected_goods_value=d.expected_goods_value,
        form_key=d.form_key,
        paypal_left=refunds.refundable,
    )
    reconcile.run_reconcile()
    assert alerts_titled("Return refund not sent") == 0  # younger than 15 minutes
    later = timezone.now() + timedelta(minutes=16)
    for _ in range(2):
        stats = dict.fromkeys(("returns_synced", "return_alerts", "errors"), 0)
        reconcile.resync_return_parts(later, stats)
    assert alerts_titled("Return refund not sent") == 1
    assert state(ret) == ("refunding", "pending")


def test_resync_alerts_about_an_approved_return_that_never_arrived(paid, owner):
    from apps.orders.tests.return_helpers import make_return

    order, _capture = paid
    make_return(order, owner)
    stats = dict.fromkeys(("returns_synced", "return_alerts", "errors"), 0)
    reconcile.resync_return_parts(timezone.now() + timedelta(days=29), stats)
    assert stats["return_alerts"] == 0
    reconcile.resync_return_parts(timezone.now() + timedelta(days=31), stats)
    assert alerts_titled("Return not received") == 1


# --- rules and reads ---------------------------------------------------------------------------
def test_start_refund_wants_a_part_exactly_for_returns(paid, owner, django_assert_num_queries):
    order, capture = paid
    with django_assert_num_queries(0):
        with pytest.raises(ValidationFailed):
            refunds.start_refund(order, capture, D("1.00"), "return", actor=owner)
        with pytest.raises(ValidationFailed):
            refunds.start_refund(order, capture, D("1.00"), "cancel", actor=owner, return_part_id=1)


def test_refund_return_refuses_a_transaction(paid, owner):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    d = data(ret, {capture.pk: D("25.00")})
    with pytest.raises(RuntimeError), transaction.atomic():
        return_refunds.refund_return(ret.pk, actor=owner, data=d)
    ret.refresh_from_db()
    assert ret.status == "received" and not ret.refund_parts.exists()


def test_sync_without_return_parts_is_one_query(paid, django_assert_num_queries):
    order, _capture = paid
    with transaction.atomic(), django_assert_num_queries(1):
        return_refunds.sync_return_parts(order)


def test_the_sweep_still_checks_a_returned_order(paid, owner):
    ret, capture = send(paid, owner, qty=2)
    order = Order.objects.get(pk=ret.order_id)
    assert order.status == "returned"
    assert capture.payment_attempt.pk in sweep._candidates(10)


# --- review fix round 1 ---------------------------------------------------------------------------
def test_a_refund_of_another_amount_settles_the_part_and_flags_the_order(paid, owner):
    order, capture = paid
    ret = received_return(order, owner, qty=1)
    script_refund(capture, D("20.00"))  # PayPal gave back less than the 25.00 asked
    return_refunds.refund_return(ret.pk, actor=owner, data=data(ret, {capture.pk: D("25.00")}))

    assert state(ret) == ("refunded", "completed")
    part = paypal_part(ret)
    assert (part.amount, part.refund_payment.amount) == (D("25.00"), D("20.00"))
    order.refresh_from_db()
    assert order.needs_review and order.status == "partially_returned"
    assert events(order, type="return_refund_amount_differs") == 1
    assert alerts_titled("Return refund has another amount") == 1
    block = owner_selectors.owner_costs(order.pk)["returns"][0]
    assert block.revenue_reversed == D("20.00")
    start_at = timezone.now() - timedelta(days=1)
    end_at = timezone.now() + timedelta(days=1)
    assert (
        owner_selectors.profit_between(start_at, end_at)
        == (owner_selectors.owner_costs(order.pk)["profit_net"])
    )
    b = balance(order)
    assert (b.paid, b.balance) == (order.total - D("20.00"), 0)
    assert (
        NotificationOutbox.objects.get(template="order_return_refunded").context["paypal_amount"]
        == "20.00"
    )
    from apps.orders.return_selectors import customer_returns

    assert customer_returns(order.pk)[0].refunded == D("20.00")  # the customer sees the real sum
    assert reconcile.run_reconcile()["returns_synced"] == 0
    with transaction.atomic():
        return_refunds.sync_return_parts(order)
    assert events(order, type="return_refund_amount_differs") == 1


def stranded(paid_order, owner) -> tuple[CustomerReturn, Payment, RefundAttempt]:
    """PayPal took the refund (it has an id), then answered with something that does not match:
    the attempt is `unknown` for good and can not be released."""
    ret, capture = send(paid_order, owner, status="PENDING")
    first = RefundAttempt.objects.get()
    FakePayPalClient.script("get_refund", refund_answer(capture, D("25.00"), currency="USD"))
    refunds.finish_refund(first.pk)
    first.refresh_from_db()
    assert first.status == RefundStatus.UNKNOWN and first.paypal_refund_id == "REF1"
    return ret, capture, first


def test_a_part_stranded_by_an_unknown_refund_can_be_dropped(paid, owner):
    ret, capture, first = stranded(paid, owner)
    part = paypal_part(ret)
    assert state(ret) == ("refunding", "pending")
    assert selectors.return_part_states([part.pk]) == {part.pk: "stranded"}
    with pytest.raises(PaymentRefused):
        refunds.release_unknown_refund(first.pk, actor=owner)

    returns_refund.drop_paypal_part(
        part.pk, actor=owner, reason="checked in PayPal", expected_status="pending"
    )
    assert state(ret) == ("closed", "dropped")
    order = Order.objects.get(pk=ret.order_id)
    assert order.needs_review
    assert alerts_titled("Dropped refund may still happen") == 1
    assert RefundAttempt.objects.get().status == RefundStatus.UNKNOWN  # the gate row stays

    webhook("REF1", capture, D("25.00"), custom_id=str(first.request_id))
    assert state(ret) == ("closed", "completed")


def test_a_dropped_part_is_not_work_for_the_sync(paid, owner, django_assert_num_queries):
    ret, _capture = send(paid, owner, raises=refusal())
    returns_refund.drop_paypal_part(paypal_part(ret).pk, actor=owner, reason="refused")
    order = Order.objects.get(pk=ret.order_id)
    with transaction.atomic(), django_assert_num_queries(1):
        return_refunds.sync_return_parts(order)


def test_a_flagged_second_refund_is_not_work_for_the_sync(paid, owner, django_assert_num_queries):
    ret, capture = send(paid, owner, raises=Timeout("slow"))
    first = RefundAttempt.objects.get()
    refunds.give_up(first.pk)
    refunds.release_unknown_refund(first.pk, actor=owner)
    script_refund(capture, D("25.00"), rid="REF2")
    return_refunds.retry_return_part(paypal_part(ret).pk, actor=owner)
    webhook("REF1", capture, D("25.00"), custom_id=str(first.request_id))
    order = Order.objects.get(pk=ret.order_id)
    assert events(order, reason="return_double_refund") == 1
    with transaction.atomic(), django_assert_num_queries(1):
        return_refunds.sync_return_parts(order)


def test_a_completed_refund_not_matched_yet_is_never_called_unsent(paid, owner, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(returns_refund, "settle_paypal_part", _raise)
        ret, _capture = send(paid, owner)
        part = paypal_part(ret)
        assert selectors.return_part_states([part.pk]) == {part.pk: "matching"}
        stats = dict.fromkeys(("returns_synced", "return_alerts", "errors"), 0)
        reconcile.resync_return_parts(timezone.now() + timedelta(minutes=16), stats)
    assert alerts_titled("Return refund not sent") == 0
    assert alerts_titled("Return refund not matched") == 1
    assert state(ret) == ("refunding", "pending")


# --- races ----------------------------------------------------------------------------------------
def test_a_drop_and_a_late_completion_at_the_same_time(paid, owner):
    ret, capture = send(paid, owner, raises=refusal())
    first = RefundAttempt.objects.get()
    part = paypal_part(ret)
    FakePayPalClient.script(
        "get_refund",
        refund_answer(capture, D("25.00"), rid="REF1", custom_id=str(first.request_id)),
    )
    late = FakePayPalClient().get_refund("REF1")

    results = run_threads(
        lambda: returns_refund.drop_paypal_part(part.pk, actor=owner, reason="refused"),
        lambda: gate.record_refund(first.pk, late),
    )
    assert not [r for r in results if "deadlock" in str(r).lower()], results
    assert not isinstance(results[1], Exception), results
    ret.refresh_from_db()
    assert state(ret) in (("closed", "completed"), ("refunded", "completed"))
    assert Payment.objects.filter(kind="refund").count() == 1
    assert ReturnLineCost.objects.count() == 1


def test_two_send_again_at_the_same_time_call_paypal_once(paid, owner):
    ret, capture = send(paid, owner, raises=refusal())
    part = paypal_part(ret)
    script_refund(capture, D("25.00"), rid="REF2")

    def again():
        return return_refunds.retry_return_part(part.pk, actor=owner)

    results = run_threads(again, again)
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(errors) == 1 and isinstance(errors[0], PaymentInFlight | PaymentRefused), results
    assert len(FakePayPalClient.calls_to("refund_capture")) == 2  # the refused one and one more
    assert state(ret) == ("refunded", "completed")
    assert Payment.objects.filter(kind="refund").count() == 1


# --- review fix round 2 ---------------------------------------------------------------------------
def test_paypal_paying_back_short_comes_off_the_delivery_fee_first(stocked, owner, staff):
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
    order = new_a(stocked, delivery="express")
    capture = _capture(order, "full")
    lifecycle.ship(order, actor=staff)
    order.refresh_from_db()
    lifecycle.deliver(order, actor=staff)
    order.refresh_from_db()
    fee = order.shipping_fee
    assert fee > 0 and order.total == D("50.00") + fee
    ret = received_return(order, owner, qty=2, reason="damaged")
    script_refund(capture, D("50.00"))  # asked: goods and fee
    d = data(ret, {capture.pk: order.total}, shipping=True)
    return_refunds.refund_return(ret.pk, actor=owner, data=d)

    ret.refresh_from_db()
    assert (ret.status, ret.shipping_refund) == ("refunded", fee)
    block = owner_selectors.owner_costs(order.pk)
    assert block["returns"][0].revenue_reversed == D("50.00")
    start_at = timezone.now() - timedelta(days=1)
    end_at = timezone.now() + timedelta(days=1)
    assert owner_selectors.profit_between(start_at, end_at) == block["profit_net"]


def test_resync_alerts_once_about_a_stranded_part_and_links_the_return(paid, owner):
    ret, _capture_row, _first = stranded(paid, owner)
    stats = dict.fromkeys(("returns_synced", "return_alerts", "errors"), 0)
    reconcile.resync_return_parts(timezone.now(), stats)
    assert alerts_titled("Return refund cannot be confirmed") == 0  # younger than 15 minutes
    for _ in range(2):
        reconcile.resync_return_parts(timezone.now() + timedelta(minutes=16), stats)
    assert alerts_titled("Return refund cannot be confirmed") == 1
    assert alerts_titled("Return refund not sent") == 0
    mail = NotificationOutbox.objects.get(context__icontains="cannot confirm")
    assert f"/portal/returns/{ret.number}/" in str(mail.context)
