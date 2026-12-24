"""OT01: the pure offer rules (OF1, OF2, OF3, OF7-OF9)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apps.marketing import offer_rules as r
from apps.marketing.tests.offer_helpers import at, fact
from apps.orders.pricing import QuoteLine

D = Decimal


@pytest.mark.parametrize(
    "price,type,value,expected",
    [
        ("32.00", "pct", "25", "24.00"),
        ("10.00", "pct", "33.33", "6.67"),
        ("0.05", "pct", "50", "0.03"),  # 0.025 -> half up
        ("9.99", "pct", "10", "8.99"),  # 8.991
        ("32.00", "amount", "8", "24.00"),
        ("32.00", "amount", "40", "-8.00"),  # not range-checked here
        ("32.00", "fixed", "19.9", "19.90"),
    ],
)
def test_offer_price_table(price, type, value, expected):
    assert r.offer_price(D(price), type, D(value)) == D(expected)


def test_offer_price_refuses_an_unknown_type():
    with pytest.raises(ValueError):
        r.offer_price(D("10"), "bogus", D("1"))


def test_pct_of():
    assert r.pct_of(D("32.00"), D("24.00")) == 25
    assert r.pct_of(D("10.00"), D("6.67")) == 33
    assert r.pct_of(D("10.00"), D("10.00")) == 0 and r.pct_of(D("0"), D("0")) == 0


@pytest.mark.parametrize(
    "type,value,problem",
    [
        ("pct", "0.01", None), ("pct", "99.99", None), ("pct", "0", "pct_range"),
        ("pct", "100", "pct_range"), ("amount", "0.01", None), ("amount", "0", "amount_range"),
        ("fixed", "0.01", None), ("fixed", "0.00", "fixed_range"), ("other", "1", "type"),
    ],
)  # fmt: skip
def test_value_bounds(type, value, problem):
    assert r.value_problem(type, D(value)) == problem


def test_usable_needs_one_cent_and_below_the_price():
    assert r.usable(D("10.00"), D("9.99")) and r.usable(D("0.02"), D("0.01"))
    assert not r.usable(D("10.00"), D("10.00")) and not r.usable(D("10.00"), D("0.00"))
    assert not r.usable(D("10.00"), D("-1.00")) and not r.usable(None, D("1.00"))


def test_status_boundaries_are_half_open():
    start, end = at(0), at(24)
    assert r.status_at(start, end, start - timedelta(seconds=1)) == "scheduled"
    assert r.status_at(start, end, start) == "active"  # OF1: starts_at <= now
    assert r.status_at(start, end, end - timedelta(seconds=1)) == "active"
    assert r.status_at(start, end, end) == "ended"  # now >= ends_at


def base_line(qty=5, price="10.00", **kw):
    p = D(price)
    return QuoteLine(1, qty, p, p, p * qty, **kw)


def test_split_full_offer_has_one_part_and_no_note():
    parts = r.split_line(base_line(qty=3), fact(left=5), at(0))
    assert len(parts) == 1
    p = parts[0]
    assert (p.qty, p.unit_price, p.list_price, p.on_offer, p.offer_line_id) == (
        3, D("8.00"), D("10.00"), True, 11,
    )  # fmt: skip
    assert p.line_total == D("24.00") and p.offer_split == ""


def test_split_by_left_gives_offer_part_then_normal_part():
    a, b = r.split_line(base_line(qty=5, gift_note="hi", gift_wrap=True), fact(left=2), at(0))
    assert (a.qty, a.unit_price, a.on_offer, a.offer_split, a.gift_note) == (
        2, D("8.00"), True, "left", "hi",
    )  # fmt: skip
    assert (b.qty, b.unit_price, b.on_offer, b.offer_line_id, b.line_total) == (
        3, D("10.00"), False, None, D("30.00"),
    )  # fmt: skip
    assert b.gift_note == "" and a.gift_wrap and b.gift_wrap  # the note stays on the offer part


def test_split_by_max_per_order():
    a, b = r.split_line(base_line(qty=5), fact(left=9, max_per_order=2), at(0))
    assert (a.qty, a.offer_split, b.qty) == (2, "max", 3)


def test_left_wins_the_label_when_it_ties_with_the_max():
    a, _ = r.split_line(base_line(qty=5), fact(left=2, max_per_order=2), at(0))
    assert a.offer_split == "left"


@pytest.mark.parametrize(
    "f,line",
    [
        (fact(left=0), base_line()),  # sold out
        (fact(starts_at=at(1)), base_line()),  # not started at the quote clock
        (fact(ends_at=at(0)), base_line()),  # ends_at is exclusive
        (fact(discount_type="fixed", value=D("10.00")), base_line()),  # not below the price (OF3)
        (fact(discount_type="amount", value=D("11.00")), base_line()),  # negative price
        (fact(discount_type="fixed", value=D("0.00")), base_line()),  # under one cent
        (fact(), base_line(error="short_stock")),  # error lines are never touched
    ],
)
def test_no_offer_means_the_line_is_returned_unchanged(f, line):
    assert r.split_line(line, f, at(0)) == [line]


def test_the_price_guard_uses_the_current_base_price_not_the_saved_one():
    # saved as 20 % off a 10.00 variant; the owner later raised the price to 50.00: still below
    parts = r.split_line(base_line(price="50.00", qty=1), fact(), at(0))
    assert parts[0].unit_price == D("40.00")
    # fixed 8.00 offer, the owner lowered the price to 7.00: no offer
    low = base_line(price="7.00", qty=1)
    assert r.split_line(low, fact(discount_type="fixed", value=D("8.00")), at(0)) == [low]


@given(
    price=st.decimals(min_value="0.01", max_value="5000", places=2),
    value=st.decimals(min_value="0.01", max_value="99.99", places=2),
    kind=st.sampled_from(["pct", "amount", "fixed"]),
    qty=st.integers(min_value=1, max_value=10),
    left=st.integers(min_value=0, max_value=12),
    maximum=st.one_of(st.none(), st.integers(min_value=1, max_value=12)),
)
def test_split_invariants(price, value, kind, qty, left, maximum):
    ql = QuoteLine(1, qty, price, price, price * qty)
    parts = r.split_line(
        ql, fact(discount_type=kind, value=value, left=left, max_per_order=maximum), at(0)
    )
    assert sum(p.qty for p in parts) == qty  # no unit is lost or doubled
    for p in parts:
        assert p.line_total == (p.unit_price * p.qty).quantize(D("0.01"))
        assert p.unit_price <= p.list_price
        if p.on_offer:
            assert D("0.01") <= p.unit_price < price and p.list_price == price
            assert p.qty <= left and (maximum is None or p.qty <= maximum)
        else:
            assert p.unit_price == price and p.offer_line_id is None
