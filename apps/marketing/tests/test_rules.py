"""CT01 / CT02: the coupon rules, pure (K2-K8, K10-K12, R4, R15, error precedence)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.marketing import messages, rules
from apps.marketing.tests.helpers import facts, price
from apps.orders.pricing import CENT, QuoteItem
from apps.orders.tests.pricing_helpers import NOW, info, item, make_ctx

D = Decimal


def test_percent_discount_rounds_half_up_and_spreads_over_the_lines():
    q = price(facts(value=D("15")), item(1, 3))  # 30.00 -> 4.50
    assert q.coupon_discount == D("4.50") and q.coupon_code == "NATALE10"
    assert q.coupon_stamp == "stamp-1" and q.coupon_error is None
    assert q.lines[0].coupon_share == D("4.50")
    assert q.total == q.subtotal - D("4.50") + q.shipping_fee
    q = price(facts(value=D("12.5")), item(1, 1))  # 10.00 -> 1.25
    assert q.coupon_discount == D("1.25")
    q = price(facts(value=D("12.5")), item(1, 1), infos=(info(1, "10.04"),))  # 1.255 -> 1.26
    assert q.coupon_discount == D("1.26")


def test_percent_is_capped_by_max_discount():
    q = price(facts(value=D("50"), max_discount=D("3.00")), item(1, 2))  # 10.00 -> cap 3.00
    assert q.coupon_discount == D("3.00")


def test_amount_is_capped_by_the_eligible_total_and_the_cart_floor():
    q = price(facts(kind="amount", value=D("5.00")), item(1, 1))
    assert q.coupon_discount == D("5.00")
    q = price(facts(kind="amount", value=D("500.00")), item(1, 1))  # never below one cent
    assert q.coupon_discount == D("10.00") - CENT and q.total > 0


def test_hundred_percent_keeps_the_total_above_zero():
    q = price(facts(value=D("100")), item(1, 1), settings={"free_shipping_threshold": None})
    assert q.coupon_discount == D("9.99") and q.total == D("5.91")
    assert q.total > 0


def test_free_shipping_waives_the_fee_and_records_it():
    q = price(facts(kind="free_shipping", value=D("0")), item(1, 1))
    assert q.coupon_discount == 0 and q.coupon_code == "NATALE10"
    assert q.shipping_waived and q.shipping_fee == 0
    assert q.coupon_shipping_waived == D("5.90")


@pytest.mark.parametrize(
    "ctx_over,settings",
    [
        ({"delivery_method": "pickup", "cap": ""}, None),  # nothing to ship
        ({}, {"free_shipping_threshold": D("5.00")}),  # already free by threshold
    ],
)
def test_free_shipping_with_nothing_to_waive_is_a_soft_error(ctx_over, settings):
    q = price(
        facts(kind="free_shipping", value=D("0")),
        item(1, 1),
        ctx_over=ctx_over,
        settings=settings,
    )
    assert q.coupon_error == "nothing_to_waive" and q.coupon_code == ""
    assert not messages.is_hard(q.coupon_error)


def test_express_is_waived_too_by_default():
    q = price(
        facts(kind="free_shipping", value=D("0")),
        item(1, 1),
        ctx_over={"delivery_method": "express"},
    )
    assert q.coupon_shipping_waived == D("9.90") and q.shipping_fee == 0


@pytest.mark.parametrize(
    "over,key,hard",
    [
        ({"status": "paused"}, "invalid", True),
        ({"starts_at": NOW + timedelta(days=1)}, "invalid", True),
        ({"ends_at": NOW}, "expired", True),
        ({"ends_at": NOW + timedelta(seconds=1)}, None, False),
        ({"max_uses": 5, "uses_total": 5}, "used_up", True),
        ({"max_uses_per_customer": 1, "uses_mine": 1}, "already_used", True),
        ({"personal": True, "recipient_match": False}, "invalid", True),
        ({"personal": True, "recipient_match": True}, None, False),
    ],
)
def test_usable_window_and_use_limits(over, key, hard):
    q = price(facts(**over), item(1, 1))
    assert q.coupon_error == key
    if key:
        assert messages.is_hard(key) is hard and q.coupon_code == "" and q.coupon_discount == 0


def test_error_precedence_expired_beats_used_up_beats_already_used_beats_minimum():
    base = {"ends_at": NOW - timedelta(hours=1), "max_uses": 1, "uses_total": 1, "uses_mine": 1}
    assert price(facts(**base, min_subtotal=D("999")), item(1, 1)).coupon_error == "expired"
    base["ends_at"] = None
    assert price(facts(**base, min_subtotal=D("999")), item(1, 1)).coupon_error == "used_up"
    base["max_uses"] = None
    assert price(facts(**base, min_subtotal=D("999")), item(1, 1)).coupon_error == "already_used"
    base["uses_mine"] = 0
    assert price(facts(**base, min_subtotal=D("999")), item(1, 1)).coupon_error == "minimum"
    paused = price(facts(status="paused", ends_at=NOW - timedelta(days=1)), item(1, 1))
    assert paused.coupon_error == "invalid"  # step 1 wins over expired


def test_minimum_is_a_soft_error_that_carries_the_missing_amount():
    q = price(facts(min_subtotal=D("40.00")), item(1, 3))  # 30.00
    assert q.coupon_error == "minimum" and not messages.is_hard("minimum")
    assert messages.missing_from_notes(q.notes) == D("10.00")
    assert price(facts(min_subtotal=D("30.00")), item(1, 3)).coupon_discount == D("3.00")


def test_unknown_facts_and_unknown_code_are_the_generic_invalid():
    assert price(None, item(1, 1)).coupon_error == "invalid"


def test_scope_categories_products_and_exclusions():
    a = info(1, "10.00", product_id=11, category_id=1)
    b = info(2, "20.00", product_id=22, category_id=2)
    cart = (item(1, 1), item(2, 1))
    q = price(
        facts(applies_to="categories", include_categories=frozenset({2})), *cart, infos=(a, b)
    )
    assert q.coupon_discount == D("2.00")
    assert [ln.coupon_share for ln in q.lines] == [D("0.00"), D("2.00")]
    q = price(facts(applies_to="products", include_products=frozenset({11})), *cart, infos=(a, b))
    assert q.coupon_discount == D("1.00")
    q = price(facts(exclude_products=frozenset({22})), *cart, infos=(a, b))
    assert q.coupon_discount == D("1.00")
    q = price(facts(exclude_categories=frozenset({1})), *cart, infos=(a, b))
    assert q.coupon_discount == D("2.00")
    # an include list that matches nothing applies to nothing
    q = price(facts(applies_to="categories", include_categories=frozenset()), *cart, infos=(a, b))
    assert q.coupon_error == "not_applicable"
    q = price(facts(applies_to="products", include_products=frozenset({99})), *cart, infos=(a, b))
    assert q.coupon_error == "not_applicable"


def test_minimum_uses_the_whole_cart_not_the_eligible_lines():
    a = info(1, "10.00", product_id=11, category_id=1)
    b = info(2, "40.00", product_id=22, category_id=2)
    f = facts(applies_to="products", include_products=frozenset({11}), min_subtotal=D("50.00"))
    assert price(f, item(1, 1), item(2, 1), infos=(a, b)).coupon_discount == D("1.00")


def test_lines_on_offer_are_skipped_and_all_on_offer_is_offer_only():
    from dataclasses import replace

    from apps.marketing.provider import CouponProvider
    from apps.orders.pricing import quote
    from apps.orders.pricing_providers import BaseProvider, NoopProvider

    class OnOffer(NoopProvider):
        name = "offer"

        def __init__(self, ids):
            self.ids = ids

        def quote(self, state):
            state.lines[:] = [replace(ln, on_offer=ln.variant_id in self.ids) for ln in state.lines]

    ctx = replace(
        make_ctx(info(1, "10.00"), info(2, "20.00")),
        coupon_code="NATALE10",
        facts={"coupon": facts()},
    )
    cart = (item(1, 1), item(2, 1))
    q = quote(cart, ctx, providers=(BaseProvider(), OnOffer({1}), CouponProvider()))
    assert q.coupon_discount == D("2.00") and q.lines[0].coupon_share == 0
    q = quote(cart, ctx, providers=(BaseProvider(), OnOffer({1, 2}), CouponProvider()))
    assert q.coupon_error == "offer_only"


def test_a_zero_discount_is_not_applied():
    q = price(facts(value=D("0.01")), item(1, 1), infos=(info(1, "0.10"),))  # 0.001 -> 0.00
    assert q.coupon_error == "not_applicable" and q.coupon_code == ""


def test_identity_unknown_makes_personal_and_per_customer_checks_pending():
    q = price(facts(identity_known=False, personal=True), item(1, 1))
    assert q.coupon_code == "NATALE10" and "pending" in q.notes
    q = price(facts(identity_known=False, personal=False, max_uses_per_customer=None), item(1, 1))
    assert "pending" not in q.notes
    # known identity: the same facts are decided, not pending
    q = price(facts(personal=True, recipient_match=False), item(1, 1))
    assert q.coupon_error == "invalid"


def test_a_coupon_that_drops_the_cart_under_the_threshold_applies_with_a_note():
    # 60.00 meets the 60 threshold (no fee); 10% off -> 54.00 pays shipping again (R4)
    q = price(facts(), item(1, 6))
    assert q.coupon_discount == D("6.00") and q.shipping_fee == D("5.90")
    assert "shipping_no_longer_free" in q.notes


def test_gate_error_final_requires_a_personal_match_even_without_identity():
    f = facts(identity_known=False, personal=True)
    assert rules.gate_error(f, NOW) is None
    assert rules.gate_error(f, NOW, final=True) == "invalid"


def test_messages_cover_every_key_and_the_generic_fallback():
    for key in (
        "invalid", "expired", "used_up", "already_used", "minimum", "offer_only",
        "not_applicable", "nothing_to_waive", "pending", "shipping_no_longer_free",
    ):  # fmt: skip
        assert str(messages.TEXTS[key])
    assert messages.message_for("???") == str(messages.TEXTS["invalid"])
    assert messages.is_hard("???") and not messages.is_hard(None)
    assert "€8.00" in messages.minimum_text(D("8"))


# --- CT02: properties --------------------------------------------------------------------------
@st.composite
def carts(draw):
    n = draw(st.integers(1, 4))
    infos = tuple(
        info(
            i + 1,
            str(draw(st.decimals(D("0.01"), D("200"), places=2))),
            product_id=draw(st.integers(1, 3)),
            category_id=draw(st.integers(1, 2)),
        )
        for i in range(n)
    )
    qtys = [draw(st.integers(1, 5)) for _ in range(n)]
    return infos, [QuoteItem(i + 1, q) for i, q in enumerate(qtys)]


@st.composite
def coupons(draw):
    kind = draw(st.sampled_from(["percent", "amount"]))
    value = (
        draw(st.decimals(D("0.01"), D("100"), places=2))
        if kind == "percent"
        else draw(st.decimals(D("0.01"), D("500"), places=2))
    )
    scope = draw(st.sampled_from(["all", "categories", "products"]))
    return facts(
        kind=kind,
        value=value,
        max_discount=draw(st.none() | st.decimals(D("0.01"), D("50"), places=2)),
        applies_to=scope,
        include_categories=frozenset(draw(st.sets(st.integers(1, 2)))),
        include_products=frozenset(draw(st.sets(st.integers(1, 3)))),
        exclude_products=frozenset(draw(st.sets(st.integers(1, 3), max_size=1))),
        min_subtotal=draw(st.none() | st.decimals(D("0"), D("100"), places=2)),
    )


@settings(max_examples=300, deadline=None)
@given(cart=carts(), f=coupons(), threshold=st.none() | st.decimals(D("1"), D("300"), places=2))
def test_ct02_discount_bounds_shares_and_total(cart, f, threshold):
    infos, items = cart
    q = price(f, *items, infos=infos, settings={"free_shipping_threshold": threshold})
    assert q.total > 0
    if q.coupon_code == "":
        assert q.coupon_discount == 0 and all(ln.coupon_share == 0 for ln in q.lines)
        return
    assert 0 < q.coupon_discount <= q.subtotal - CENT
    assert sum(ln.coupon_share for ln in q.lines) == q.coupon_discount
    for ln, inf in zip(q.lines, infos, strict=True):
        assert 0 <= ln.coupon_share <= ln.line_total
        in_scope = (
            f.applies_to == "all"
            or (f.applies_to == "categories" and inf.category_id in f.include_categories)
            or (f.applies_to == "products" and inf.product_id in f.include_products)
        ) and inf.product_id not in f.exclude_products
        if not in_scope:
            assert ln.coupon_share == 0
    # the free-shipping threshold is judged on subtotal - discount (K9)
    goods = q.subtotal - q.coupon_discount
    if threshold is not None and goods >= threshold:
        assert q.shipping_fee == 0
    elif q.shipping_error is None:
        assert q.shipping_fee == D("5.90")


def test_make_ctx_default_has_no_coupon_facts():
    assert make_ctx().facts == {}
