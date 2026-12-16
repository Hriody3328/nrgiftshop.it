"""T31, T38: nothing that would move or close an order runs while a PayPal payment is in flight
(`capturing`, `pending`, refund `pending`); a mere `created` attempt is voided instead (S15, A3,
A10)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.orders.errors import PaymentInFlight, TransitionRefused
from apps.orders.models import Order, Payment
from apps.orders.services import ledger, lifecycle
from apps.orders.services.expiry import expire_due
from apps.orders.tests.svc import paypal_in
from apps.payments.hooks import has_payment_in_flight
from apps.payments.models import AttemptStatus, PaymentAttempt, RefundAttempt, RefundStatus
from apps.payments.tests.helpers import balance_order, new_a, start

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
IN_FLIGHT = [AttemptStatus.CAPTURING, AttemptStatus.PENDING]


def fresh(order: Order) -> Order:
    return Order.objects.get(pk=order.pk)


def force(att: PaymentAttempt, status: str) -> None:
    PaymentAttempt.objects.filter(pk=att.pk).update(status=status)


def expired(order: Order) -> Order:
    Order.objects.filter(pk=order.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    return fresh(order)


@pytest.mark.parametrize("status", IN_FLIGHT)
def test_expire_due_skips_an_order_with_a_payment_in_flight(stocked, status):
    order = new_a(stocked)
    force(start(order), status)
    expired(order)
    assert "skipped 1" in expire_due()
    assert fresh(order).status == "new"


def test_expire_due_voids_a_created_attempt_and_expires_the_order(stocked):
    order = new_a(stocked)
    att = start(order)
    expired(order)
    expire_due()
    assert fresh(order).status == "expired"
    att.refresh_from_db()
    assert att.status == AttemptStatus.VOIDED and att.status_reason == "expired"


@pytest.mark.parametrize("status", IN_FLIGHT)
def test_start_cancel_is_refused_in_flight(owner, stocked, status):
    order = new_a(stocked)
    force(start(order), status)
    with pytest.raises((TransitionRefused, PaymentInFlight)):
        lifecycle.start_cancel(order, actor=owner, reason="no")
    assert fresh(order).status == "new"


def test_start_cancel_voids_a_created_attempt(owner, stocked):
    order = new_a(stocked)
    att = start(order)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    assert fresh(order).status == "cancelled"
    assert PaymentAttempt.objects.get(pk=att.pk).status == AttemptStatus.VOIDED


@pytest.mark.parametrize("status", IN_FLIGHT)
def test_switch_to_c_is_refused_in_flight(owner, stocked, status):
    order = new_a(stocked, delivery="pickup")
    force(start(order), status)
    with pytest.raises(PaymentInFlight):
        lifecycle.switch_to_c(order, actor=owner, reason="phone call")


def test_switch_to_c_voids_a_created_attempt(owner, stocked):
    order = new_a(stocked, delivery="pickup")
    att = start(order)
    lifecycle.switch_to_c(order, actor=owner, reason="phone call")
    assert fresh(order).payment_option == "C"
    assert PaymentAttempt.objects.get(pk=att.pk).status == AttemptStatus.VOIDED


@pytest.mark.parametrize("status", IN_FLIGHT)
def test_refuse_delivery_is_refused_in_flight(owner, staff, stocked, status):
    order = balance_order(owner, staff, stocked, ready=True)
    force(start(order, "balance"), status)
    with pytest.raises(PaymentInFlight):
        lifecycle.refuse_delivery(order, actor=staff, reason="not home")
    assert fresh(order).status == "ready_for_pickup"


def test_refuse_delivery_voids_a_created_attempt(owner, staff, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    att = start(order, "balance")
    lifecycle.refuse_delivery(order, actor=staff, reason="not home")
    assert fresh(order).status == "delivery_refused"
    assert PaymentAttempt.objects.get(pk=att.pk).status == AttemptStatus.VOIDED


@pytest.mark.parametrize("status", IN_FLIGHT)
def test_a_staff_payment_is_refused_in_flight(owner, staff, stocked, status):
    order = balance_order(owner, staff, stocked)
    force(start(order, "balance"), status)
    with pytest.raises(PaymentInFlight):
        ledger.record_staff_payment(order, method="cash", amount=10, actor=staff)


def paid_cancelling(stocked, owner):
    order = new_a(stocked)
    paypal_in(order, str(order.total))
    lifecycle.start_cancel(order, actor=owner, reason="x")
    order.refresh_from_db()
    return order, Payment.objects.get(order=order, kind="payment")


def test_t31_abort_cancel_is_refused_while_a_cancel_refund_is_pending(stocked, owner):
    order, capture = paid_cancelling(stocked, owner)
    RefundAttempt.objects.create(order=order, capture=capture, amount=order.total, reason="cancel")
    assert has_payment_in_flight(order)
    with pytest.raises(TransitionRefused):
        lifecycle.abort_cancel(order, actor=owner, reason="changed my mind")


def test_finish_cancel_waits_for_a_pending_refund(stocked, owner):
    order, capture = paid_cancelling(stocked, owner)
    RefundAttempt.objects.create(order=order, capture=capture, amount=order.total, reason="cancel")
    with pytest.raises(TransitionRefused):
        lifecycle.finish_cancel(order)


def test_leaving_in_flight_saves_the_status_then_refires_the_hook(stocked, owner, spy):
    """A3 / S15: a failed refund attempt is saved as `failed` BEFORE `on_ledger_changed` fires
    again under the same lock, so a handler already sees nothing in flight."""
    from django.db import transaction

    from apps.orders import hooks as order_hooks
    from apps.orders.services._common import lock_order
    from apps.payments.hooks import release_attempt, release_refund_attempt

    order, capture = paid_cancelling(stocked, owner)
    att = RefundAttempt.objects.create(
        order=order, capture=capture, amount=order.total, reason="cancel"
    )
    seen: list[bool] = []
    order_hooks.register_on_ledger_changed(lambda o: seen.append(has_payment_in_flight(o)))
    before = spy.ledger
    with transaction.atomic():
        lock_order(order.pk)
        release_refund_attempt(
            RefundAttempt.objects.select_for_update().get(pk=att.pk), RefundStatus.FAILED, "x"
        )
    assert spy.ledger == before + 1 and seen == [False]
    assert fresh(order).status == "cancelling"  # still paid: the cancel waits for a real refund
    pay = start(new_a(stocked, ip="ip-9"))
    force(pay, AttemptStatus.CAPTURING)
    with transaction.atomic():
        lock_order(pay.order_id)
        release_attempt(PaymentAttempt.objects.select_for_update().get(pk=pay.pk), "declined", "x")
    assert spy.ledger == before + 2 and seen[-1] is False
