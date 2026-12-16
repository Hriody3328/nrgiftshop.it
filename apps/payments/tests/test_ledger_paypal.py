"""The PayPal ledger writers (WP3): rows satisfy the DB CHECKs, events are written, hooks fire,
the refund credit uses plan-005's formula, a reversal fires `on_reversal`."""

from decimal import Decimal

import pytest
from django.db import transaction

from apps.orders.errors import PaymentRefused
from apps.orders.models import Order, OrderCredit, OrderEvent, Payment
from apps.orders.selectors import balance
from apps.orders.services import ledger_paypal as lp
from apps.orders.services._common import lock_order
from apps.orders.tests.svc import paypal_in
from apps.payments.tests.helpers import new_a

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def capture(order: Order, amount: str, cid: str = "CAPX1", **kw) -> Payment:
    with transaction.atomic():
        locked = lock_order(order.pk)
        return lp.record_verified_capture(
            locked, capture_id=cid, amount=D(amount), fee=D("1.00"), net=D(amount) - 1, **kw
        )


def test_capture_row_event_hook_and_auto_confirm(stocked, spy):
    order = new_a(stocked)
    row = capture(order, str(order.total), purpose="full")
    assert (row.kind, row.method, row.paypal_capture_id) == ("payment", "paypal", "CAPX1")
    assert row.verified_at is not None and row.paypal_fee == D("1.00")
    assert row.recorded_by_id is None
    assert spy.ledger == 1 and spy.reversal == 0
    event = OrderEvent.objects.get(order=order, type="paypal_payment")
    assert event.data["payment_id"] == row.pk and event.data["purpose"] == "full"
    order.refresh_from_db()
    assert order.status == "confirmed"  # plan-005 decided, not us


def test_capture_link_runs_before_the_hook(stocked):
    order = new_a(stocked)
    seen = []
    from apps.orders import hooks

    saved = hooks.registered_hooks()
    hooks.register_on_ledger_changed(lambda o: seen.append("hook"))
    try:
        capture(order, "10.00", link=lambda p: seen.append("link"))
    finally:
        hooks.restore_hooks(saved)
    assert seen == ["link", "hook"]


def test_same_capture_id_twice_is_refused_by_the_db(stocked):
    order = new_a(stocked)
    capture(order, "10.00")
    with pytest.raises(Exception):  # noqa: B017  (IntegrityError: ord_pay_capture_unique)
        capture(order, "10.00")


def _paid_order(stocked, amount="55.90"):
    order = new_a(stocked)
    paypal_in(order, amount)
    cap = Payment.objects.get(order=order, kind="payment")
    return order, cap


def refund(order, cap, amount, rid="REFX1", **kw):
    with transaction.atomic():
        return lp.record_paypal_refund(
            lock_order(order.pk), refund_id=rid, amount=D(amount), related_payment=cap, **kw
        )


def test_refund_writes_row_and_credit_by_the_owner_formula(stocked, spy):
    order, cap = _paid_order(stocked)
    written = refund(order, cap, "20.00")
    assert written.payment.kind == "refund" and written.payment.paypal_refund_id == "REFX1"
    assert written.payment.related_payment_id == cap.pk
    assert written.credit is not None and written.credit.amount == D("20.00") and not written.capped
    b = balance(Order.objects.get(pk=order.pk))
    assert b.balance == 0 and b.paid == D("35.90")  # the refund did not re-open the balance
    assert spy.ledger >= 1


def test_refund_absorbs_overpayment_first(stocked):
    order, cap = _paid_order(stocked, "65.90")  # 10.00 too much
    written = refund(order, cap, "10.00")
    assert written.credit is None  # the whole refund only absorbed the overpayment
    assert balance(Order.objects.get(pk=order.pk)).balance == 0


def test_refund_credit_is_capped_and_the_order_flagged(stocked):
    order, cap = _paid_order(stocked, "10.00")
    OrderCredit.objects.create(order=order, amount=D("50.00"), reason="x")  # 5.90 still due
    written = refund(order, cap, "20.00")  # more than was paid: the cap bites
    assert written.capped
    assert written.credit is not None and written.credit.amount == D("5.90")
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "credit_capped"


def test_dashboard_refund_has_no_credit_then_classify_adds_it_on_a_new_order(stocked, owner):
    order, cap = _paid_order(stocked)
    written = refund(order, cap, "20.00", with_credit=False)
    assert written.credit is None
    assert balance(Order.objects.get(pk=order.pk)).balance == D("20.00")
    with transaction.atomic():
        credit = lp.record_paypal_refund_credit(
            lock_order(order.pk), refund_payment=written.payment, actor=owner, reason="return"
        )
    assert credit is not None and credit.amount == D("20.00")  # allowed on New: tied to the row
    assert balance(Order.objects.get(pk=order.pk)).balance == 0
    with pytest.raises(PaymentRefused), transaction.atomic():  # once per row
        lp.record_paypal_refund_credit(
            lock_order(order.pk), refund_payment=written.payment, actor=owner, reason="again"
        )


def test_classify_refuses_a_row_that_is_not_a_paypal_refund(stocked, owner):
    order, cap = _paid_order(stocked)
    with pytest.raises(PaymentRefused), transaction.atomic():
        lp.record_paypal_refund_credit(
            lock_order(order.pk), refund_payment=cap, actor=owner, reason="x"
        )


def test_reversal_row_carries_the_resource_id_and_fires_on_reversal(stocked, spy):
    order, cap = _paid_order(stocked)
    with transaction.atomic():
        rev = lp.record_paypal_reversal(
            lock_order(order.pk), resource_id="REV1", amount=D("55.90"), related_payment=cap
        )
    assert rev.kind == "reversal" and rev.paypal_refund_id == "REV1"
    assert rev.paypal_event_key == "reversal:REV1" and rev.related_payment_id == cap.pk
    assert spy.reversal == 1
    assert balance(Order.objects.get(pk=order.pk)).balance == D("55.90")
    with pytest.raises(Exception), transaction.atomic():  # noqa: B017  one resource, one row
        lp.record_paypal_reversal(
            lock_order(order.pk), resource_id="REV1", amount=D("1.00"), related_payment=cap
        )


def test_reinstatement_must_relate_to_a_reversal(stocked):
    order, cap = _paid_order(stocked)
    with transaction.atomic():
        rev = lp.record_paypal_reversal(
            lock_order(order.pk), resource_id="REV2", amount=D("10.00"), related_payment=cap
        )
        back = lp.record_paypal_reinstatement(
            lock_order(order.pk), resource_id="WON1", amount=D("10.00"), related_payment=rev
        )
    assert back.kind == "reinstatement" and back.paypal_event_key == "reinstatement:WON1"
    with pytest.raises(Exception), transaction.atomic():  # noqa: B017  DB guard: a reversal only
        lp.record_paypal_reinstatement(
            lock_order(order.pk), resource_id="WON2", amount=D("1.00"), related_payment=cap
        )
