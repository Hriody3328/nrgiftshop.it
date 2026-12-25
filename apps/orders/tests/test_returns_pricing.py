"""plan-012 A3b: the value of each returned unit (largest remainder of the line net)."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from apps.orders import pricing

from .return_helpers import delivered_online, line_of

D = Decimal


def test_the_extra_cents_sit_on_the_first_units():
    values = pricing.unit_values(D("10.00"), 3, D("1.00"))
    assert values == [D("9.67"), D("9.67"), D("9.66")]
    assert sum(values) == D("29.00")


@pytest.mark.parametrize(
    ("price", "qty", "share"),
    [("10.00", 3, "0.00"), ("3.33", 7, "2.00"), ("0.05", 4, "0.19"), ("12.50", 1, "12.50")],
)
def test_partial_returns_never_give_back_more_than_the_line_paid(price, qty, share):
    line = SimpleNamespace(unit_price=D(price), qty=qty, coupon_share=D(share))
    net = D(price) * qty - D(share)
    parts = [pricing.units_value(line, i, 1) for i in range(1, qty + 1)]
    assert sum(parts) == net
    first = pricing.units_value(line, 1, qty // 2)
    rest = pricing.units_value(line, qty // 2 + 1, qty - qty // 2)
    assert first + rest == net
    assert max(parts) - min(parts) <= D("0.01")


def test_units_outside_the_line_are_refused():
    line = SimpleNamespace(unit_price=D("1.00"), qty=2, coupon_share=D("0.00"))
    for first, n in ((0, 1), (3, 1), (2, 2)):
        with pytest.raises(ValueError):
            pricing.units_value(line, first, n)


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_the_unit_values_and_the_shipping_make_the_order_total(owner, staff, variant):
    order = delivered_online(owner, staff, variant, qty=3)
    line = line_of(order)
    assert pricing.units_value(line, 1, line.qty) + order.shipping_fee == order.total
