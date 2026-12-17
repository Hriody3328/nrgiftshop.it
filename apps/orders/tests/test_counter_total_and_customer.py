"""T08b and T09: `expected_total`, the pure `counter_quote`, and the linked customer checks."""

from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.orders.errors import PriceChanged, QuoteRefused, ValidationFailed
from apps.orders.models import Order, Payment
from apps.orders.pricing import QuoteItem
from apps.orders.services.counter import (
    CounterPayment,
    counter_quote,
    create_counter_sale,
    refusal_codes,
)
from apps.orders.tests.svc import make_customer, stock_up
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 5)
    return variant


def test_counter_quote_total_equals_the_created_order_total(stocked, staff):
    items = [QuoteItem(stocked.pk, 2)]
    q = counter_quote(items)
    assert refusal_codes(q) is None and q.total == D("50.00")
    order = create_counter_sale(items, CounterPayment("cash"), actor=staff)
    assert order.total == q.total and Payment.objects.get(order=order).amount == q.total


def test_counter_quote_refusal_codes(stocked):
    assert refusal_codes(counter_quote([])) is not None  # nothing to sell
    unknown = refusal_codes(counter_quote([QuoteItem(999999, 1)]))
    assert unknown


def test_an_expected_total_mismatch_is_price_changed_and_records_nothing(stocked, staff):
    with pytest.raises(PriceChanged) as err:
        create_counter_sale(
            [QuoteItem(stocked.pk, 2)],
            CounterPayment("cash"),
            actor=staff,
            expected_total=D("45.00"),
        )
    assert err.value.extra["quote"].total == D("50.00")
    assert not Order.objects.exists() and not Payment.objects.exists()
    assert VariantStock.objects.get(variant=stocked).on_hand == 5


def test_a_matching_expected_total_sells_and_a_bad_basket_is_refused(stocked, staff):
    create_counter_sale(
        [QuoteItem(stocked.pk, 2)], CounterPayment("cash"), actor=staff, expected_total=D("50.00")
    )
    with pytest.raises(QuoteRefused):
        create_counter_sale([], CounterPayment("cash"), actor=staff, expected_total=D("1"))


def sale_for(stocked, owner, customer):
    return create_counter_sale(
        [QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=owner, customer=customer
    )


def test_a_valid_customer_link_works(stocked, owner):
    buyer = make_customer()
    assert sale_for(stocked, owner, buyer).user_id == buyer.pk


def test_the_linked_customer_must_be_a_live_customer(stocked, owner, staff):
    inactive = make_customer()
    User.objects.filter(pk=inactive.pk).update(is_active=False)
    erased = make_customer()
    User.objects.filter(pk=erased.pk).update(is_active=False, erased_at=timezone.now())
    for bad in (staff, inactive, erased):
        with pytest.raises(ValidationFailed) as err:
            sale_for(stocked, owner, bad)
        assert "customer" in err.value.errors
    assert not Order.objects.exists() and VariantStock.objects.get(variant=stocked).on_hand == 5


def test_a_stale_customer_object_is_re_read_from_the_database(stocked, owner):
    buyer = make_customer()
    User.objects.filter(pk=buyer.pk).update(is_active=False)  # the passed object still says active
    with pytest.raises(ValidationFailed):
        sale_for(stocked, owner, buyer)
