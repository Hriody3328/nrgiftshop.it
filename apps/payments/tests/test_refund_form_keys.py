"""T43 (PayPal part, plan-008 R1 / S04): the PayPal refund form carries the same guards as the
other money forms: `expected_balance`, `expected_paid`, `expected_row_left` under the order lock
and a one-time `form_key` stored as `MoneyFormKey(paypal_refund)` in the transaction that records
the refund intent, before any PayPal call."""

from decimal import Decimal
from uuid import uuid4

import pytest

from apps.orders.errors import StaleOrder
from apps.orders.models import MoneyFormKey, Order
from apps.orders.selectors import balance
from apps.orders.services import lifecycle
from apps.payments.models import RefundAttempt, RefundStatus
from apps.payments.services import refunds
from apps.payments.tests.wp4_helpers import paid_a_order, script_refund
from integrations.paypal.fake import FakePayPalClient
from integrations.paypal.protocol import NotConfigured

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def cancelling(stocked, owner):
    order, capture, _att = paid_a_order(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    order.refresh_from_db()
    return order, capture


def guards(order, capture, key=None) -> dict:
    live = balance(Order.objects.get(pk=order.pk))
    return {
        "expected_balance": live.balance,
        "expected_paid": live.paid,
        "expected_row_left": refunds.refundable(capture),
        "form_key": key or uuid4(),
    }


def refund(order, capture, owner, amount="10.00", **g):
    return refunds.start_refund(order, capture, D(amount), "cancel", actor=owner, **g)


def test_the_key_is_stored_with_the_intent_before_the_paypal_call(stocked, owner, monkeypatch):
    order, capture = cancelling(stocked, owner)
    g = guards(order, capture)
    seen = {}
    real = FakePayPalClient.refund_capture

    def spy(self, *args, **kwargs):
        seen["key"] = MoneyFormKey.objects.filter(key=g["form_key"]).exists()
        seen["attempt"] = RefundAttempt.objects.filter(order=order).exists()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(FakePayPalClient, "refund_capture", spy)
    script_refund(capture, D("10.00"))
    attempt = refund(order, capture, owner, **g)
    assert seen == {"key": True, "attempt": True}  # both committed before PayPal heard of it
    assert attempt.status == RefundStatus.COMPLETED
    row = MoneyFormKey.objects.get(key=g["form_key"])
    assert row.action == MoneyFormKey.Action.PAYPAL_REFUND and row.order_id == order.pk


def test_a_second_use_of_the_key_is_refused_and_nothing_goes_to_paypal(stocked, owner):
    order, capture = cancelling(stocked, owner)
    g = guards(order, capture)
    FakePayPalClient.script("refund_capture", NotConfigured("no keys"))  # a definite refusal
    first = refund(order, capture, owner, **g)
    assert first.status == RefundStatus.FAILED  # the money did not move: the page is still true
    assert guards(order, capture, g["form_key"]) | {"form_key": g["form_key"]} == g
    with pytest.raises(StaleOrder) as err:
        refund(order, capture, owner, **g)
    assert "This was already done." in err.value.reasons
    assert RefundAttempt.objects.filter(order=order).count() == 1
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1


def test_a_double_submit_of_a_good_refund_refunds_once(stocked, owner):
    order, capture = cancelling(stocked, owner)
    g = guards(order, capture)
    script_refund(capture, D("10.00"))
    refund(order, capture, owner, **g)
    with pytest.raises(StaleOrder):  # the first one moved the numbers, or reused the key
        refund(order, capture, owner, **g)
    assert RefundAttempt.objects.filter(order=order).count() == 1
    assert len(FakePayPalClient.calls_to("refund_capture")) == 1


@pytest.mark.parametrize("field", ["expected_balance", "expected_paid", "expected_row_left"])
def test_a_stale_value_writes_nothing_and_the_key_stays_unused(stocked, owner, field):
    order, capture = cancelling(stocked, owner)
    g = guards(order, capture)
    g[field] = g[field] + D("1.00")
    with pytest.raises(StaleOrder):
        refund(order, capture, owner, **g)
    assert not RefundAttempt.objects.exists()
    assert not MoneyFormKey.objects.filter(key=g["form_key"]).exists()
    assert not FakePayPalClient.calls_to("refund_capture")


def test_a_refusal_after_the_key_rolls_the_key_back(stocked, owner):
    from apps.orders.errors import PaymentRefused

    order, capture = cancelling(stocked, owner)
    g = guards(order, capture)
    with pytest.raises(PaymentRefused):
        refund(order, capture, owner, amount="99.00", **g)  # more than can be refunded
    assert not MoneyFormKey.objects.filter(key=g["form_key"]).exists()
    script_refund(capture, D("10.00"))
    assert refund(order, capture, owner, **g).status == RefundStatus.COMPLETED  # same key, fixed


def test_guards_are_all_or_nothing(stocked, owner):
    order, capture = cancelling(stocked, owner)
    with pytest.raises(ValueError, match="all four"):
        refund(order, capture, owner, form_key=uuid4())
    assert not RefundAttempt.objects.exists()


def test_service_callers_without_a_form_still_work(stocked, owner):
    order, capture = cancelling(stocked, owner)
    script_refund(capture, D("10.00"))
    assert refund(order, capture, owner).status == RefundStatus.COMPLETED
    assert not MoneyFormKey.objects.exists()
