"""plan-012 A3b: real-thread races of the return writers. Every one takes the Order lock first:
one winner, no deadlock."""

from decimal import Decimal

import pytest

from apps.orders.errors import StaleOrder
from apps.orders.models import Payment, ReturnLineCost, ReturnRefund
from apps.stock.models import VariantStock

from .return_helpers import (
    delivered_online,
    make_return,
    paypal_delivered,
    receive,
    received_return,
    refund,
    rows_of,
    settle,
)
from .svc import assert_stock_ok
from .test_races import run_threads

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_ready")]
D = Decimal


def failures(results):
    return [r for r in results if isinstance(r, Exception)]


def on_hand(variant):
    return VariantStock.objects.get(variant=variant).on_hand


def test_two_receives_move_the_stock_once(owner, staff, variant):
    order = delivered_online(owner, staff, variant, qty=2)
    ret = make_return(order, owner, qty=2)[0]
    before = on_hand(variant)
    results = run_threads(lambda: receive(ret, owner, 2), lambda: receive(ret, staff, 2))
    assert not failures(results), results
    assert on_hand(variant) == before + 2
    assert_stock_ok()


def test_a_receive_and_a_refund_at_the_same_time(owner, staff, variant):
    order = delivered_online(owner, staff, variant, qty=2)
    first = received_return(order, owner)
    second = make_return(order, owner)[0]
    cash = rows_of(order, "cash")[0]
    results = run_threads(
        lambda: receive(second, staff),
        lambda: refund(first, owner, "25.00", {cash.pk: D("25.00")}),
    )
    assert not failures(results), results
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == ("refunded", "received")
    assert_stock_ok()


def test_two_refunds_pay_once(owner, staff, variant):
    order = delivered_online(owner, staff, variant, qty=2)
    ret = received_return(order, owner)
    cash = rows_of(order, "cash")[0]

    def go():
        return refund(ret.__class__.objects.get(pk=ret.pk), owner, "25.00", {cash.pk: D("25.00")})

    results = run_threads(go, go)
    errors = failures(results)
    assert len(errors) == 1 and isinstance(errors[0], StaleOrder), results
    assert Payment.objects.filter(order=order, kind="refund").count() == 1
    assert ReturnRefund.objects.count() == 1 and ReturnLineCost.objects.count() == 1


def test_a_refund_and_a_settle_of_the_same_order(owner, staff, variant):
    order = paypal_delivered(owner, staff, variant, qty=2)
    capture = rows_of(order, "paypal")[0]
    first = received_return(order, owner)
    part = refund(first, owner, "25.00", {capture.pk: D("25.00")}).paypal_parts[0]
    second = received_return(order, owner)
    results = run_threads(
        lambda: settle(part),
        lambda: refund(second, owner, "25.00", {capture.pk: D("25.00")}),
    )
    # the second refund either ran after the settle, or was refused while the first was open
    first.refresh_from_db()
    assert first.status == "refunded", results
    assert Payment.objects.filter(order=order, kind="refund").count() == 1
    second.refresh_from_db()
    assert second.status in ("received", "refunding"), results
    assert not [r for r in failures(results) if "deadlock" in str(r).lower()], results
