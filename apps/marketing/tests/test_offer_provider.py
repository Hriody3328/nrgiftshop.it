"""OT02, OT03, OT04: the real OfferProvider through `apps.orders.pricing.quote` (no database)."""

from dataclasses import replace
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.marketing import rules
from apps.marketing.tests.helpers import facts as coupon_facts
from apps.marketing.tests.offer_helpers import at, fact
from apps.orders.pricing import quote
from apps.orders.pricing_providers import get_providers
from apps.orders.tests.pricing_helpers import info, item, make_ctx

D = Decimal


def price(items, *infos, offers=None, coupon=None, code="", settings_=None, **over):
    ctx = make_ctx(*(infos or (info(1, "10.00"),)), settings=settings_, **over)
    facts = {"offer": offers} if offers is not None else {}
    if coupon is not None:
        facts["coupon"] = coupon
    return quote(items, replace(ctx, facts=facts, coupon_code=code))


def test_the_registry_holds_the_real_offer_provider():
    from apps.marketing.offer_provider import OfferProvider

    assert any(type(p) is OfferProvider for p in get_providers())


def test_no_facts_means_no_change():
    q = price([item(1, 3)])
    assert [(ln.qty, ln.unit_price, ln.on_offer) for ln in q.lines] == [(3, D("10.00"), False)]
    assert q.offers == () and q.subtotal == D("30.00") and q.savings == D("0.00")


def test_full_offer_one_part():
    q = price([item(1, 3)], offers={1: fact(left=5)})
    assert [(ln.qty, ln.unit_price, ln.list_price, ln.on_offer) for ln in q.lines] == [
        (3, D("8.00"), D("10.00"), True)
    ]
    assert q.subtotal == D("24.00") and q.savings == D("6.00") and q.ok
    assert q.offers == ((11, 3, "8.00", "stamp-1"),)


def test_split_by_left_keeps_one_cart_line_two_quote_lines_and_recomputes_totals():
    q = price([item(1, 5)], offers={1: fact(left=2)})
    assert [(ln.qty, ln.unit_price, ln.on_offer) for ln in q.lines] == [
        (2, D("8.00"), True),
        (3, D("10.00"), False),
    ]
    assert q.lines[0].offer_split == "left"
    assert q.subtotal == D("46.00") and q.savings == D("4.00")
    assert q.offers == ((11, 2, "8.00", "stamp-1"),)


def test_split_by_max_per_order():
    q = price([item(1, 5)], offers={1: fact(left=9, max_per_order=2)})
    assert [ln.qty for ln in q.lines] == [2, 3] and q.lines[0].offer_split == "max"


def test_sold_out_or_price_changed_gives_the_normal_price():
    for f in (fact(left=0), fact(discount_type="fixed", value=D("10.00"))):
        q = price([item(1, 2)], offers={1: f})
        assert [(ln.qty, ln.unit_price, ln.on_offer) for ln in q.lines] == [(2, D("10.00"), False)]
        assert q.offers == ()


def test_a_closed_window_at_the_quote_clock_is_no_offer():
    q = price([item(1, 1)], offers={1: fact(ends_at=at(0))})  # make_ctx now == NOW == ends_at
    assert not q.lines[0].on_offer


def test_error_lines_stay_untouched_and_other_lines_still_get_the_offer():
    q = price(
        [item(1, 200), item(2, 1)],  # 200 > max_line_qty (10)
        info(1, "10.00"), info(2, "20.00"),
        offers={1: fact(left=5), 2: fact(variant_id=2, offer_line_id=12, left=5)},
    )  # fmt: skip
    bad, good = q.lines
    assert bad.error == "line_qty_cap" and not bad.on_offer
    assert good.on_offer and good.unit_price == D("16.00")
    assert q.subtotal == D("16.00")  # the error line adds nothing
    assert q.offers == ((12, 1, "16.00", "stamp-1"),)


def test_a_duplicate_cart_item_is_still_a_duplicate_error():
    q = price([item(1, 1), item(1, 2)], offers={1: fact()})
    assert [ln.error for ln in q.lines] == ["duplicate_item", "duplicate_item"]
    assert q.offers == ()


def test_two_variants_two_offers_sorted_and_savings_sum():
    q = price(
        [item(1, 2), item(2, 2)], info(1, "10.00"), info(2, "20.00"),
        offers={1: fact(), 2: fact(variant_id=2, offer_line_id=3, stamp="s2")},
    )  # fmt: skip
    assert q.offers == ((3, 2, "16.00", "s2"), (11, 2, "8.00", "stamp-1"))
    assert q.savings == D("12.00")


def test_compare_at_price_is_not_the_struck_price_of_an_offer_part():
    q = price([item(1, 4)], info(1, "10.00", compare_at_price=D("14.00")), offers={1: fact(left=2)})
    offer_part, normal = q.lines
    assert offer_part.list_price == D("10.00")  # the normal price, not the compare-at
    assert normal.list_price == D("14.00") and normal.unit_price == D("10.00")
    assert q.savings == D("4.00") + D("8.00")  # 2 x 2.00 (offer) + 2 x 4.00 (compare-at)


# --- OT04: coupons skip the offer part (OF11, K4) ----------------------------------------------
def test_coupon_discounts_only_the_normal_part_of_a_split_line():
    q = price(
        [item(1, 5)], offers={1: fact(left=2)},
        coupon=coupon_facts(value=D("10")), code="NATALE10",
    )  # fmt: skip
    offer_part, normal = q.lines
    assert offer_part.coupon_share == D("0.00") and normal.coupon_share == D("3.00")
    assert q.coupon_discount == D("3.00") and q.coupon_code == "NATALE10"
    assert q.subtotal == D("46.00") and q.total == D("43.00") + q.shipping_fee


def test_a_coupon_has_nothing_to_discount_when_everything_is_on_offer():
    q = price(
        [item(1, 2)], offers={1: fact(left=5)}, coupon=coupon_facts(value=D("10")), code="NATALE10"
    )
    assert q.coupon_error == rules.OFFER_ONLY and q.coupon_discount == D("0.00")
    assert q.lines[0].coupon_share == D("0.00")


def test_free_shipping_counts_the_subtotal_after_offers():
    # 7 x 10.00 = 70 (free shipping at 60); with the offer 7 x 8.00 = 56 < 60: shipping is due
    plain = price([item(1, 7)])
    offered = price([item(1, 7)], offers={1: fact(left=9)})
    assert plain.shipping_fee == D("0.00") and offered.shipping_fee == D("5.90")


# --- OT03: invariants over random carts and offers ---------------------------------------------
@settings(max_examples=150, deadline=None)
@given(
    prices=st.lists(
        st.decimals(min_value="0.05", max_value="300", places=2), min_size=1, max_size=4
    ),
    qtys=st.lists(st.integers(min_value=1, max_value=10), min_size=4, max_size=4),
    kinds=st.lists(st.sampled_from(["pct", "amount", "fixed"]), min_size=4, max_size=4),
    values=st.lists(
        st.decimals(min_value="0.01", max_value="99.99", places=2), min_size=4, max_size=4
    ),
    lefts=st.lists(st.integers(min_value=0, max_value=12), min_size=4, max_size=4),
    maxima=st.lists(
        st.one_of(st.none(), st.integers(min_value=1, max_value=12)), min_size=4, max_size=4
    ),
)
def test_money_invariants_over_random_carts_and_offers(prices, qtys, kinds, values, lefts, maxima):
    n = len(prices)
    infos = [info(i + 1, str(p)) for i, p in enumerate(prices)]
    offers = {
        i + 1: fact(
            variant_id=i + 1, offer_line_id=100 + i, discount_type=kinds[i], value=values[i],
            left=lefts[i], max_per_order=maxima[i],
        )
        for i in range(n)
    }  # fmt: skip
    q = price([item(i + 1, qtys[i]) for i in range(n)], *infos, offers=offers)
    ok = [ln for ln in q.lines if ln.error is None]
    assert q.subtotal == sum((ln.line_total for ln in ok), D("0.00"))
    assert q.savings == sum(((ln.list_price - ln.unit_price) * ln.qty for ln in ok), D("0.00"))
    assert q.savings >= 0
    assert sum(ln.qty for ln in ok) == sum(qtys[:n])
    for ln in ok:
        assert ln.unit_price <= ln.list_price
        assert ln.unit_price >= D("0.01") and ln.line_total > 0
        assert ln.on_offer == (ln.offer_line_id is not None)
    for i in range(n):
        used = sum(ln.qty for ln in ok if ln.variant_id == i + 1 and ln.on_offer)
        assert used <= lefts[i] and (maxima[i] is None or used <= maxima[i])
    assert q.total > 0
    assert sum(o[1] for o in q.offers) == sum(ln.qty for ln in ok if ln.on_offer)


@pytest.mark.parametrize("qty,left,expected", [(1, 1, [1]), (2, 1, [1, 1]), (3, 9, [3])])
def test_quote_parts_by_qty_and_left(qty, left, expected):
    q = price([item(1, qty)], offers={1: fact(left=left)})
    assert [ln.qty for ln in q.lines] == expected
