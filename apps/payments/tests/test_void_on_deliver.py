"""Delivering voids open PayPal attempts and expires the pay token (plan-008 R9, T18)."""

from decimal import Decimal

import pytest

from apps.orders import hooks
from apps.orders.models import Order
from apps.orders.services import lifecycle
from apps.orders.services import pay_token as pt
from apps.payments.errors import AttemptConflict, OrderNotFound
from apps.payments.models import AttemptStatus, PaymentAttempt
from apps.payments.services import attempts
from apps.payments.services.attempts import Access
from apps.payments.tests.helpers import balance_order, script_paid

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def ready_order(owner, staff, stocked):
    return balance_order(owner, staff, stocked, ready=True)


def open_pay_attempt(order, staff) -> tuple[Order, str]:
    pt.issue_pay_token(order, actor=staff)
    live = Order.objects.get(pk=order.pk)
    paypal_id = attempts.create_attempt(
        live.number, "balance", access=Access.PAY, grant_expires_at=live.pay_token_expires_at
    )
    return live, paypal_id


def test_t18_collect_and_deliver_voids_the_attempt_and_kills_the_token(ready_order, staff):
    order, paypal_id = open_pay_attempt(ready_order, staff)
    att = PaymentAttempt.objects.get(paypal_order_id=paypal_id)
    assert att.status == AttemptStatus.CREATED and pt.pay_token_live(order)
    lifecycle.collect_and_deliver(
        order, actor=staff, method="cash", amount=D("50.00"), pin=_pin(order)
    )
    after = Order.objects.get(pk=order.pk)
    assert after.status == "delivered" and not pt.pay_token_live(after)
    assert PaymentAttempt.objects.get(pk=att.pk).status == AttemptStatus.VOIDED
    script_paid(att)
    with pytest.raises(AttemptConflict):  # a later capture is refused
        attempts.capture_attempt(paypal_id, access=Access.PAY)


def test_t18_a_new_pay_attempt_after_delivery_is_refused(ready_order, staff):
    order, _ = open_pay_attempt(ready_order, staff)
    lifecycle.collect_and_deliver(
        order, actor=staff, method="cash", amount=D("50.00"), pin=_pin(order)
    )
    after = Order.objects.get(pk=order.pk)
    with pytest.raises(OrderNotFound):  # no live token
        attempts.create_attempt(after.number, "balance", access=Access.PAY)


def test_t18_deliver_fires_the_void_hook_with_delivered(ready_order, staff):
    from apps.orders.services import ledger

    ledger.record_staff_payment(ready_order, method="cash", amount=D("50.00"), actor=staff)
    pt_before = Order.objects.get(pk=ready_order.pk)
    seen: list[str] = []
    saved = hooks.registered_hooks()
    hooks.register_void_open_attempts(lambda o, reason: seen.append(reason))
    try:
        lifecycle.deliver(pt_before, actor=staff, pin=_pin(pt_before))
    finally:
        hooks.restore_hooks(saved)
    assert seen == ["delivered"]


def _pin(order: Order) -> str:
    from apps.orders import pin

    o = Order.objects.get(pk=order.pk)
    return pin.pin_for(o.pk, o.pin_version) if o.delivery_method == "pickup" else ""
