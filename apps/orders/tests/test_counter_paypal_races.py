"""plan-024 WP1: real-thread races around a held counter sale, and the stock drift that only the
deferred trigger sees."""

from datetime import timedelta
from unittest import mock
from uuid import uuid4

import pytest
from django.db.models import F
from django.utils import timezone

from apps.orders.models import Order, Payment
from apps.orders.pricing import QuoteItem
from apps.orders.services import counter_paypal, lifecycle
from apps.orders.services.counter import CounterPayment, place_counter_sale
from apps.orders.services.counter_paypal import HoldRefused, SaleWaiting
from apps.orders.services.expiry import expire_due
from apps.orders.tests.counter_paypal_helpers import capture, hold, payments
from apps.orders.tests.svc import assert_stock_ok, stock_up
from apps.orders.tests.test_races import run_threads
from apps.stock.errors import ShortStockError
from apps.stock.models import VariantStock

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("shop_ready", "owner"),
]


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 10)
    return variant


def stock(variant) -> tuple[int, int]:
    row = VariantStock.objects.get(variant=variant)
    return row.on_hand, row.reserved


def ok(results: list) -> None:
    assert all(not isinstance(r, Exception) for r in results), results


def test_two_tills_and_the_last_piece(owner, staff, variant):
    stock_up(owner, variant, 1)
    results = run_threads(lambda: hold(staff, (variant, 1)), lambda: hold(owner, (variant, 1)))
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(errors) == 1 and isinstance(errors[0], ShortStockError), results
    assert Order.objects.count() == 1 and stock(variant) == (1, 1)
    assert_stock_ok()


def test_two_posts_of_one_staff_member_make_one_sale(stocked, staff):
    results = run_threads(
        lambda: hold(staff, (stocked, 1)),
        lambda: place_counter_sale(
            [QuoteItem(stocked.pk, 1)],
            CounterPayment("cash"),
            actor=staff,
            sale_key=uuid4().hex,
        ),
    )
    # either the hold wins and the cash sale is refused, or the cash sale is done first
    held = Order.objects.filter(status="new").count()
    errors = [r for r in results if isinstance(r, Exception)]
    assert held == 1 and all(isinstance(e, SaleWaiting) for e in errors), results
    assert Order.objects.count() == 2 - len(errors)
    results = run_threads(
        lambda: hold(staff, (stocked, 1), other_customer=False),
        lambda: hold(staff, (stocked, 1), other_customer=False),
    )
    assert all(isinstance(r, SaleWaiting) for r in results), results
    assert_stock_ok()


@pytest.mark.parametrize("rival", ["cancel", "expiry", "switch", "new_qr"])
def test_a_capture_against_a_rival_action(stocked, staff, rival):
    order = hold(staff, (stocked, 2))
    rivals = {
        "cancel": lambda: counter_paypal.cancel_held(order, actor=staff),
        "expiry": lambda: expire_due(now=timezone.now() + timedelta(minutes=16)),
        "switch": lambda: counter_paypal.switch_payment(order, method="cash", actor=staff),
        "new_qr": lambda: counter_paypal.renew_hold(order, actor=staff),
    }
    paid, other = run_threads(lambda: capture(order), rivals[rival])
    assert not isinstance(paid, Exception), paid  # the money is never lost
    row = Order.objects.get(pk=order.pk)
    methods = sorted(method for _kind, method in payments(row))
    state = (row.status, methods, stock(stocked))
    capture_first = ("delivered", ["paypal"], (8, 0))
    rival_first = {
        "cancel": ("cancelled", ["paypal"], (10, 0)),
        "expiry": ("expired", ["paypal"], (10, 0)),
        "switch": ("delivered", ["cash", "paypal"], (8, 0)),
        "new_qr": capture_first,  # a new QR alone never loses a capture (the gate judges it)
    }
    assert state in (capture_first, rival_first[rival]), (state, other)
    if state == capture_first and rival in ("cancel", "switch"):
        assert isinstance(other, Exception), other  # the rival found nothing left to do
    assert_stock_ok()


def test_two_switches_at_once_take_one_payment(stocked, staff, owner):
    order = hold(staff, (stocked, 2))
    results = run_threads(
        lambda: counter_paypal.switch_payment(order, method="cash", actor=staff),
        lambda: counter_paypal.switch_payment(order, method="cash", actor=owner),
    )
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(errors) == 1 and isinstance(errors[0], HoldRefused), results
    assert Payment.objects.filter(order=order).count() == 1 and stock(stocked) == (8, 0)
    assert_stock_ok()


def test_a_capture_against_another_sale_of_the_same_variants(owner, staff, variant, variant2):
    stock_up(owner, variant, 10)
    stock_up(owner, variant2, 10)
    order = hold(staff, (variant, 2), (variant2, 1))
    results = run_threads(
        lambda: capture(order),
        lambda: place_counter_sale(
            [QuoteItem(variant2.pk, 1), QuoteItem(variant.pk, 1)],
            CounterPayment("cash"),
            actor=owner,
        ),
    )
    ok(results)
    assert Order.objects.get(pk=order.pk).status == "delivered"
    assert stock(variant) == (7, 0) and stock(variant2) == (8, 0)
    assert_stock_ok()


def test_stock_drift_cannot_take_the_payment_with_it(stocked, staff):
    """The counter is pushed off inside the delivery: nothing in Python notices, only the
    deferred trigger. It must fail inside the savepoint, not at COMMIT."""
    order = hold(staff, (stocked, 2))
    real = lifecycle.record_costs

    def drift(o, taken):
        real(o, taken)
        VariantStock.objects.filter(variant=stocked).update(reserved=F("reserved") + 1)

    with mock.patch.object(lifecycle, "record_costs", side_effect=drift):
        capture(order)
    row = Order.objects.get(pk=order.pk)  # committed
    assert row.status == "new" and row.delivered_at is None
    assert row.needs_review and row.review_reason == "store_completion_failed"
    assert payments(row) == [("payment", "paypal")]
    assert stock(stocked) == (10, 2)
    assert_stock_ok()
