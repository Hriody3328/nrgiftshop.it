"""quote(): table tests and hypothesis property tests (T02, O13). Pure: no database."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apps.orders import pricing
from apps.orders.pricing import CustomerRef, QuoteItem, coupon_share, quote
from apps.orders.pricing_providers import (
    DEFAULT_PROVIDERS,
    BaseProvider,
    CouponProvider,
    DepositProvider,
    NoopProvider,
    OfferProvider,
    PricingProvider,
    ShippingProvider,
    get_providers,
    isolated_registry,
    load_facts,
    register_facts_loader,
    register_provider,
)
from apps.orders.tests.pricing_helpers import FixedDiscount, info, item, make_ctx

D = Decimal
PROP = settings(max_examples=150, deadline=None)


def providers_with(discount: Decimal, waive: bool = False) -> tuple[PricingProvider, ...]:
    return (
        BaseProvider(),
        OfferProvider(),
        FixedDiscount(discount, waive),
        ShippingProvider(),
        DepositProvider(),
    )


# --- base provider ---------------------------------------------------------


def test_subtotal_savings_and_list_price():
    ctx = make_ctx(
        info(1, "8.00", compare_at_price=D("10.00")), info(2, "5.00"), delivery_method="pickup"
    )
    q = quote([item(1, 3), item(2, 2)], ctx)
    assert (q.subtotal, q.savings, q.total) == (D("34.00"), D("6.00"), D("34.00"))
    first = q.lines[0]
    assert (first.list_price, first.unit_price, first.line_total) == (
        D("10.00"), D("8.00"), D("24.00"),
    )  # fmt: skip
    assert q.lines[1].list_price == D("5.00")
    assert q.ok


def test_compare_at_below_price_is_not_a_saving():
    q = quote([item(1, 2)], make_ctx(info(1, "8.00", compare_at_price=D("5.00"))))
    assert q.savings == D("0.00") and q.lines[0].list_price == D("8.00")


@pytest.mark.parametrize(
    "over",
    [
        {"variant_active": False},
        {"product_active": False},
        {"category_active": False},
        {"price": None},
        {"price": D("0.00")},
    ],
)
def test_unbuyable_variant_is_a_line_error_not_a_crash(over):
    first = info(1, **{"price": "10.00", **over})
    q = quote([item(1, 1), item(2, 1)], make_ctx(first, info(2, "4.00")))
    bad, good = q.lines
    assert bad.error == pricing.UNBUYABLE and bad.line_total == 0
    assert good.error is None
    assert q.subtotal == D("4.00") and not q.ok


def test_unknown_variant_is_unbuyable():
    q = quote([item(99, 1)], make_ctx(info(1)))
    assert q.lines[0].error == pricing.UNBUYABLE and not q.ok


def test_line_cap_and_order_cap():
    ctx = make_ctx(info(1), info(2), settings={"max_line_qty": 5, "max_order_units": 8})
    assert quote([item(1, 5)], ctx).lines[0].error is None
    assert quote([item(1, 6)], ctx).lines[0].error == pricing.LINE_QTY_CAP
    q = quote([item(1, 5), item(2, 4)], ctx)  # 9 units > 8
    assert q.order_errors == (pricing.ORDER_UNITS_CAP,) and not q.ok
    assert quote([item(1, 5), item(2, 3)], ctx).order_errors == ()


@pytest.mark.parametrize("qty", [0, -1])
def test_bad_qty(qty):
    q = quote([item(1, qty)], make_ctx(info(1)))
    assert q.lines[0].error == pricing.BAD_QTY and not q.ok


def test_only_n_left():
    q = quote([item(1, 4)], make_ctx(info(1, available=3)))
    line = q.lines[0]
    assert (line.error, line.available) == (pricing.SHORT_STOCK, 3)
    assert quote([item(1, 3)], make_ctx(info(1, available=3))).ok
    assert quote([item(1, 1)], make_ctx(info(1, available=-2))).lines[0].available == 0


def test_duplicate_variant_lines_are_both_flagged():
    q = quote([item(1, 1), item(1, 2)], make_ctx(info(1)))
    assert [ln.error for ln in q.lines] == [pricing.DUPLICATE, pricing.DUPLICATE]


def test_empty_basket_is_not_ok():
    q = quote([], make_ctx(info(1)))
    assert pricing.EMPTY in q.order_errors and not q.ok and q.total == 0


# --- shipping ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "fee", "waived"),
    [("59.99", "5.90", False), ("60.00", "0.00", True), ("60.01", "0.00", True)],
)
def test_free_shipping_threshold_edge(price, fee, waived):
    q = quote([item(1, 1)], make_ctx(info(1, price)))
    assert (q.shipping_fee, q.shipping_waived) == (D(fee), waived)
    assert q.total == q.subtotal + D(fee)


def test_free_shipping_null_threshold_is_never_free():
    ctx = make_ctx(info(1, "999.00"), settings={"free_shipping_threshold": None})
    assert quote([item(1, 1)], ctx).shipping_fee == D("5.90")


def test_threshold_compares_after_the_discount():
    ctx = make_ctx(info(1, "62.00"))
    q = quote([item(1, 1)], ctx, providers_with(D("5.00")))
    assert q.subtotal - q.coupon_discount == D("57.00") and q.shipping_fee == D("5.90")
    q = quote([item(1, 1)], ctx, providers_with(D("2.00")))
    assert q.shipping_fee == D("0.00")


def test_a_free_shipping_coupon_waives_the_fee():
    q = quote([item(1, 1)], make_ctx(info(1, "10.00")), providers_with(D("0"), waive=True))
    assert q.shipping_fee == 0 and q.shipping_waived


def test_pickup_costs_nothing():
    q = quote([item(1, 1)], make_ctx(info(1, "10.00"), delivery_method="pickup"))
    assert q.shipping_fee == 0 and q.total == D("10.00") and q.shipping_error is None


def test_inactive_or_missing_method_is_a_shipping_error():
    ctx = make_ctx(info(1))
    off = {**ctx.methods, "standard": replace(ctx.methods["standard"], active=False)}
    assert (
        quote([item(1)], replace(ctx, methods=off)).shipping_error == pricing.SHIPPING_UNAVAILABLE
    )
    assert quote([item(1)], replace(ctx, delivery_method="drone")).shipping_error == (
        pricing.SHIPPING_UNAVAILABLE
    )


@pytest.mark.parametrize(
    ("cap", "error"), [("50100", None), ("50121", None), ("20100", "express_cap")]
)
def test_express_only_in_its_caps(cap, error):
    q = quote([item(1)], make_ctx(info(1, "10.00"), delivery_method="express", cap=cap))
    assert q.shipping_error == error
    assert (q.shipping_fee == D("9.90")) is (error is None)


@pytest.mark.parametrize(
    ("utc_h", "utc_m", "after"), [(7, 0, False), (10, 59, False), (11, 0, False), (11, 1, True)]
)
def test_express_cutoff_is_recorded_not_enforced(utc_h, utc_m, after):
    # cut-off 12:00 shop time (Europe/Rome = UTC+1 in December): after means strictly later
    now = datetime(2026, 12, 14, utc_h, utc_m, tzinfo=UTC)
    q = quote([item(1)], make_ctx(info(1, "10.00"), delivery_method="express", now=now))
    assert q.express_after_cutoff is after and q.shipping_error is None


# --- deposit -----------------------------------------------------------------


def dep(price, option="B", **s):
    ctx = make_ctx(info(1, price), payment_option=option, delivery_method="pickup", settings=s)
    return quote([item(1)], ctx)


def test_deposit_only_for_option_b():
    assert dep("100.00", "B").deposit == D("30.00")
    assert dep("100.00", "A").deposit == D("0.00")
    assert dep("100.00", "C").deposit == D("0.00")


@pytest.mark.parametrize(
    ("price", "settings_", "expected"),
    [
        ("0.01", {}, "0.01"),  # min 10 but never above the total
        ("5.00", {}, "5.00"),
        ("20.00", {}, "10.00"),  # 30% = 6.00 < min
        ("100.00", {}, "30.00"),
        ("30.00", {"deposit_full_below": D("30.00")}, "30.00"),  # full_below is inclusive
        ("30.01", {"deposit_full_below": D("30.00")}, "10.00"),  # 30% = 9.003 -> min 10
        ("100.00", {"deposit_min": D("1.00"), "deposit_pct": 0}, "1.00"),
        ("0.05", {"deposit_min": D("0.01"), "deposit_pct": 50}, "0.03"),  # 0.025 -> 0.03
        ("0.03", {"deposit_min": D("0.01"), "deposit_pct": 50}, "0.02"),  # 0.015 -> 0.02
    ],
)
def test_deposit_edges(price, settings_, expected):
    q = dep(price, **settings_)
    assert q.deposit == D(expected) and 0 < q.deposit <= q.total


def test_deposit_uses_total_with_shipping():
    ctx = make_ctx(info(1, "20.00"), payment_option="B", delivery_method="express", cap="50100")
    q = quote([item(1)], ctx)  # 20 + 9.90 = 29.90; 30% = 8.97 -> min 10
    assert q.total == D("29.90") and q.deposit == D("10.00")


# --- option gating inside quote ------------------------------------------------


def test_forbidden_option_makes_the_quote_not_ok():
    q = quote([item(1)], make_ctx(info(1), payment_option="B", level="guest"))
    assert q.option_error == "needs_account" and not q.ok
    q = quote([item(1)], make_ctx(info(1), payment_option="Z"))
    assert q.option_error == pricing.UNKNOWN_OPTION


def test_c_over_the_limit_uses_the_final_total():
    ctx = make_ctx(info(1, "150.00"), payment_option="C", delivery_method="pickup")
    assert quote([item(1)], ctx).option_error is None
    assert quote([item(1, 2)], ctx).option_error == "over_pay_later_limit"


# --- provider order and hooks -----------------------------------------------------


def test_default_provider_order_and_noop_hooks():
    assert [p.name for p in DEFAULT_PROVIDERS] == ["base", "offer", "coupon", "shipping", "deposit"]
    for p in DEFAULT_PROVIDERS:
        assert p.reserve(object(), object()) is None and p.release(object()) is None
        assert p.consume(object()) is None
    assert CouponProvider().name == "coupon"
    with isolated_registry(empty=True):  # apps.marketing registers the real coupon provider
        assert get_providers() == DEFAULT_PROVIDERS


def test_registry_registers_coupon_and_offer_only_and_restores():
    class Fake(NoopProvider):
        name = "coupon"

    before = get_providers()
    with isolated_registry():
        fake = Fake()
        register_provider("coupon", fake)
        assert get_providers()[2] is fake
        assert [p.name for p in get_providers()] == [
            "base", "offer", "coupon", "shipping", "deposit"
        ]  # fmt: skip
        with pytest.raises(ValueError):
            register_provider("shipping", ShippingProvider())
        with pytest.raises(ValueError):
            register_provider("offer", fake)  # the name must equal the slot
        with pytest.raises(ValueError):
            register_facts_loader("base", lambda **kw: None)
    assert get_providers() == before  # restored


def test_load_facts_skips_blank_code_and_passes_context():
    calls = []

    def loader(*, coupon_code, customer, now):
        calls.append((coupon_code, customer, now))
        return {"code": coupon_code}

    with isolated_registry(empty=True):
        register_facts_loader("coupon", loader)
        assert load_facts(coupon_code="  ", customer=None, now=make_ctx().now) == {}
        assert calls == []
        ref = CustomerRef(7, ("a@x.test",))
        out = load_facts(coupon_code=" nat10 ", customer=ref, now=make_ctx().now)
        assert out == {"coupon": {"code": "nat10"}} and calls[0][1] is ref


def test_quote_uses_the_registered_provider_and_reports_the_coupon_fields():
    with isolated_registry():
        register_provider("coupon", FixedDiscount(D("5.00")))
        q = quote([item(1, 2)], make_ctx(info(1, "10.00")))
    assert q.coupon_discount == D("5.00") and q.coupon_code == "FIXED"
    assert sum(ln.coupon_share for ln in q.lines) == D("5.00")
    assert q.total_savings == q.savings + D("5.00")


def test_shipping_fee_for_gates_like_the_shipping_provider():
    ctx = make_ctx(info(1, "10.00"))
    fee = ctx.methods["standard"].fee
    assert pricing.shipping_fee_for(ctx, D("10.00")) == fee
    assert pricing.shipping_fee_for(ctx, D("0.00")) == D("0.00")
    assert pricing.shipping_fee_for(replace(ctx, delivery_method="pickup"), D("10.00")) == D("0.00")
    over = ctx.settings.free_shipping_threshold
    if over is not None:
        assert pricing.shipping_fee_for(ctx, over) == D("0.00")


# --- coupon_share -------------------------------------------------------------------


def test_coupon_share_largest_remainder_examples():
    assert coupon_share(D("10.00"), [D("10"), D("10"), D("10")]) == [
        D("3.34"),
        D("3.33"),
        D("3.33"),
    ]
    assert coupon_share(D("0.01"), [D("5"), D("5")]) == [D("0.01"), D("0.00")]
    assert coupon_share(D("0"), [D("5")]) == [D("0.00")]
    with pytest.raises(ValueError):
        coupon_share(D("11"), [D("5"), D("5")])


@PROP
@given(
    totals=st.lists(st.decimals(D("0.01"), D("999.99"), places=2), min_size=1, max_size=8),
    pct=st.integers(0, 100),
)
def test_prop_coupon_shares_sum_to_the_discount(totals, pct):
    whole = sum(totals)
    discount = (whole * pct / 100).quantize(D("0.01"), rounding=ROUND_HALF_UP)
    shares = coupon_share(discount, totals)
    assert sum(shares) == discount
    assert all(0 <= s <= t for s, t in zip(shares, totals, strict=True))


# --- property tests on quote() ---------------------------------------------------------

prices = st.decimals(D("0.01"), D("999.99"), places=2)


@st.composite
def baskets(draw):
    n = draw(st.integers(1, 6))
    infos = [
        info(
            i + 1,
            str(draw(prices)),
            compare_at_price=draw(st.none() | prices),
            available=1000,
        )
        for i in range(n)
    ]
    items = [QuoteItem(i + 1, draw(st.integers(1, 10)), "", draw(st.booleans())) for i in range(n)]
    s = {
        "free_shipping_threshold": draw(st.none() | st.decimals(D("1"), D("500"), places=2)),
        "deposit_pct": draw(st.integers(0, 100)),
        "deposit_min": draw(st.decimals(D("1"), D("50"), places=2)),
        "deposit_full_below": draw(st.sampled_from([D("0"), D("5"), D("20")])),
        "max_order_units": 999,
    }
    ctx = make_ctx(
        *infos,
        settings=s,
        delivery_method=draw(st.sampled_from(["standard", "express", "pickup"])),
        payment_option=draw(st.sampled_from(["A", "B", "C"])),
        cap="50100",
    )
    discount = draw(st.decimals(D("0"), D("5000"), places=2))
    return items, ctx, discount, draw(st.booleans())


@PROP
@given(baskets())
def test_prop_total_identity_and_positive(data):
    items, ctx, discount, waive = data
    q = quote(items, ctx, providers_with(discount, waive))
    assert q.total == q.subtotal - q.coupon_discount + q.shipping_fee
    assert q.coupon_discount <= max(q.subtotal - D("0.01"), D("0"))
    assert q.subtotal > 0 and q.total >= D("0.01")
    assert q.savings >= 0 and q.shipping_fee >= 0
    assert q.total == q.total.quantize(D("0.01"))


@PROP
@given(baskets())
def test_prop_deposit_bounds(data):
    items, ctx, discount, waive = data
    q = quote(items, ctx, providers_with(discount, waive))
    if q.payment_option == "B":
        assert 0 < q.deposit <= q.total
    else:
        assert q.deposit == 0


@PROP
@given(baskets())
def test_prop_deterministic_and_order_independent(data):
    items, ctx, discount, waive = data
    prov = providers_with(discount, waive)
    a = quote(items, ctx, prov)
    assert quote(items, ctx, prov) == a
    b = quote(list(reversed(items)), ctx, prov)
    assert (a.subtotal, a.savings, a.coupon_discount, a.shipping_fee, a.total, a.deposit) == (
        b.subtotal, b.savings, b.coupon_discount, b.shipping_fee, b.total, b.deposit,
    )  # fmt: skip

    def plain(q):  # the stub's tie-break of equal shares follows the line order
        return sorted(
            (replace(ln, coupon_share=D("0")) for ln in q.lines), key=lambda ln: ln.variant_id
        )

    assert plain(a) == plain(b)


@PROP
@given(
    price=st.decimals(D("0.01"), D("999.99"), places=2),
    qty=st.integers(1, 10),
)
def test_prop_line_total_is_exact_cents(price, qty):
    q = quote([item(1, qty)], make_ctx(info(1, str(price)), delivery_method="pickup"))
    assert q.lines[0].line_total == price * qty == q.subtotal
