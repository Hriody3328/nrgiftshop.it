"""T08b and T09: `expected_total`, the pure `counter_quote`, and the linked customer checks."""

from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.orders.errors import CouponRefused, PriceChanged, QuoteRefused, ValidationFailed
from apps.orders.models import Order, OrderLine, OrderLineCost, Payment
from apps.orders.pricing import QuoteItem
from apps.orders.pricing_providers import (
    isolated_registry,
    register_facts_loader,
    register_provider,
)
from apps.orders.services.counter import (
    CounterPayment,
    counter_quote,
    create_counter_sale,
    refusal_codes,
)
from apps.orders.tests.pricing_helpers import FakeCoupon, FakeOffer
from apps.orders.tests.svc import assert_stock_ok, make_customer, stock_up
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


# --- coupon (plan-011 K20) --------------------------------------------------------------------
@pytest.fixture
def fake_coupon():
    with isolated_registry():
        provider = FakeCoupon()
        register_provider("coupon", provider)
        register_facts_loader("coupon", provider.loader)
        yield provider


def test_counter_coupon_prices_stores_reserves_and_consumes_in_one_sale(
    stocked, staff, fake_coupon
):
    items = [QuoteItem(stocked.pk, 2)]
    q = counter_quote(items, coupon_code="ten")
    assert q.coupon_code == "TEN" and q.total == D("45.00")
    order = create_counter_sale(items, CounterPayment("cash"), actor=staff, coupon_code="ten")
    assert (order.coupon_code, order.coupon_discount, order.total) == ("TEN", D("5.00"), q.total)
    assert Payment.objects.get(order=order).amount == q.total
    assert sum(OrderLine.objects.filter(order=order).values_list("coupon_share", flat=True)) == D(
        "5.00"
    )
    assert [c[0] for c in fake_coupon.calls] == ["reserve", "consume"]


def test_counter_coupon_that_does_not_apply_is_refused_and_writes_nothing(
    stocked, staff, fake_coupon
):
    for code, key in (("EXPIRED", "expired"), ("NOPE", "invalid")):
        with pytest.raises(CouponRefused) as err:
            create_counter_sale(
                [QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=staff, coupon_code=code
            )
        assert err.value.code == key
    assert not Order.objects.exists() and fake_coupon.calls == []


def test_counter_reserve_failure_rolls_the_sale_back(stocked, staff, fake_coupon):
    fake_coupon.fail_reserve = "used_up"
    with pytest.raises(CouponRefused):
        create_counter_sale(
            [QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=staff, coupon_code="TEN"
        )
    assert not Order.objects.exists() and not Payment.objects.exists()
    assert VariantStock.objects.get(variant=stocked).on_hand == 5


def test_counter_passes_the_linked_customer_to_the_facts_loader(stocked, owner, staff, fake_coupon):
    seen = []

    def loader(*, coupon_code, customer, now):
        seen.append(customer)
        return fake_coupon.loader(coupon_code=coupon_code, customer=customer, now=now)

    register_facts_loader("coupon", loader)
    buyer = make_customer()
    create_counter_sale(
        [QuoteItem(stocked.pk, 1)],
        CounterPayment("cash"),
        actor=owner,
        customer=buyer,
        coupon_code="TEN",
    )
    assert seen[-1].user_id == buyer.pk and buyer.email.lower() in seen[-1].emails


def test_counter_sale_with_a_split_line_over_two_fifo_lots(owner, staff, variant):
    stock_up(owner, variant, 3, cost="5.00")
    stock_up(owner, variant, 3, cost="7.00")
    fake = FakeOffer({variant.pk: (11, 2, "20.00", "s1", "left")})
    with isolated_registry():
        register_provider("offer", fake)
        register_facts_loader("offer", fake.loader, always=True)
        o = create_counter_sale(
            [QuoteItem(variant.pk, 5)],
            CounterPayment("cash"),
            actor=staff,
            expected_total=D("115.00"),
        )
    lines = list(OrderLine.objects.filter(order=o).order_by("position"))
    assert [(ln.qty, ln.unit_price) for ln in lines] == [(2, D("20.00")), (3, D("25.00"))]
    assert Payment.objects.get(order=o).amount == o.total == D("115.00")
    cost_total = sum(c.cost_total for c in OrderLineCost.objects.filter(order_line__order=o))
    assert cost_total == D("29.00")  # 3 * 5 + 2 * 7
    assert VariantStock.objects.get(variant=variant).on_hand == 1
    assert [c[0] for c in fake.calls if c[0] != "loader"] == ["reserve", "consume"]
    assert_stock_ok()
