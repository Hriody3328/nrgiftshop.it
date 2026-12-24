"""plan-010 OF-B: the orders seam for offers, tested with a fake provider (not marketing):
split quote, coupon after a split, fingerprint, `offer_differs`, placement, facts seam, cart parts,
reorder grouping."""

from decimal import Decimal

import pytest

from apps.orders.cart import selectors, services
from apps.orders.cart.reorder import reorder_into_cart
from apps.orders.errors import CouponRefused, OfferChanged, PriceChanged
from apps.orders.fingerprint import (
    canonical,
    check_fingerprint,
    make_fingerprint,
    offer_differs,
)
from apps.orders.models import CartItem, Order, OrderLine
from apps.orders.pricing import ORDER_UNITS_CAP, quote
from apps.orders.pricing_providers import (
    isolated_registry,
    load_facts,
    register_facts_loader,
    register_provider,
)
from apps.orders.tests.factories import make_line, make_order
from apps.orders.tests.pricing_helpers import (
    NOW,
    FakeCoupon,
    FakeOffer,
    FixedDiscount,
    info,
    item,
    make_ctx,
)
from apps.orders.tests.svc import (
    assert_stock_ok,
    items_of,
    make_customer,
    place,
    stock_up,
)
from apps.stock.models import StockReservation, VariantStock

D = Decimal


def offer_quote(qty=5, n=2, price="8.00", stamp="s1", split="left", providers=None, **over):
    fake = FakeOffer({1: (11, n, price, stamp, split)})
    from apps.orders.pricing_providers import (
        DEFAULT_PROVIDERS,
    )

    chain = providers or [DEFAULT_PROVIDERS[0], fake, *DEFAULT_PROVIDERS[2:]]
    return quote([item(1, qty)], make_ctx(info(1, "10.00"), **over), providers=chain), fake


# --- pure: quote with a split -------------------------------------------------------------
def test_split_quote_parts_totals_and_savings():
    q, _ = offer_quote()
    assert [(ln.qty, ln.unit_price, ln.on_offer, ln.offer_line_id) for ln in q.lines] == [
        (2, D("8.00"), True, 11),
        (3, D("10.00"), False, None),
    ]
    assert q.lines[0].offer_split == "left" and q.lines[1].offer_split == ""
    assert q.subtotal == sum((ln.line_total for ln in q.lines), D("0.00")) == D("46.00")
    assert q.savings == D("4.00") and q.total > 0 and q.ok
    assert q.offers == ((11, 2, "8.00", "s1"),)


def test_units_cap_counts_each_unit_once_with_a_split():
    ok, _ = offer_quote(qty=10, n=4, settings={"max_order_units": 10})
    assert ORDER_UNITS_CAP not in ok.order_errors
    over, _ = offer_quote(qty=10, n=4, settings={"max_order_units": 9})
    assert ORDER_UNITS_CAP in over.order_errors  # 10 units, not 14


def test_coupon_after_a_split_spreads_over_both_parts():
    from apps.orders.pricing_providers import DEFAULT_PROVIDERS

    fake = FakeOffer({1: (11, 2, "8.00", "s1", "left")})
    chain = [DEFAULT_PROVIDERS[0], fake, FixedDiscount(D("5.00")), *DEFAULT_PROVIDERS[3:]]
    q = quote([item(1, 5)], make_ctx(info(1, "10.00")), providers=chain)
    assert len(q.lines) == 2 and q.coupon_discount == D("5.00")
    assert sum((ln.coupon_share for ln in q.lines), D("0.00")) == D("5.00")
    assert all(ln.coupon_share <= ln.line_total for ln in q.lines)
    assert q.total == q.subtotal - D("5.00") + q.shipping_fee


# --- fingerprint --------------------------------------------------------------------------
def test_fingerprint_changes_with_an_offer_part_and_not_without_change():
    base, _ = offer_quote()
    token = make_fingerprint(base)
    assert check_fingerprint(token, offer_quote()[0])
    assert not check_fingerprint(token, offer_quote(price="7.00")[0])
    assert not check_fingerprint(token, offer_quote(stamp="s2")[0])
    assert not check_fingerprint(token, offer_quote(n=3)[0])
    plain = quote([item(1, 5)], make_ctx(info(1, "10.00")))
    assert not check_fingerprint(token, plain)
    data = canonical(base)
    assert data["offers"] == [[11, 2, "8.00", "s1"]] and data["savings"] == "4.00"
    assert [ln[5] for ln in data["lines"]] == [11, 0]


def test_offer_differs_ended_changed_none():
    base, _ = offer_quote()
    token = make_fingerprint(base)
    assert offer_differs(token, offer_quote()[0]) is None
    assert offer_differs(token, offer_quote(price="7.00")[0]) == "changed"
    assert offer_differs(token, offer_quote(stamp="s2")[0]) == "changed"
    ended = quote([item(1, 5)], make_ctx(info(1, "10.00")))
    assert offer_differs(token, ended) == "ended"
    assert offer_differs("garbage", ended) is None and offer_differs(None, ended) is None
    # a page without offers, now with one: changed (not ended)
    assert offer_differs(make_fingerprint(ended), base) == "changed"


def test_canonical_coerces_offer_entries_for_signing():
    from dataclasses import replace
    from datetime import UTC, datetime

    from django.core import signing

    base, _ = offer_quote()
    odd = replace(base, offers=((11, 2, D("8.00"), datetime(2026, 1, 2, 3, 4, tzinfo=UTC)),))
    data = canonical(odd)
    assert data["offers"] == [[11, 2, "8.00", "2026-01-02 03:04:00+00:00"]]
    assert signing.loads(make_fingerprint(odd), salt="orders.quote") == data


def test_old_format_token_is_refused_and_never_raises():
    from django.core import signing

    plain = quote([item(1, 5)], make_ctx(info(1, "10.00")))
    old = canonical(plain)
    del old["offers"], old["savings"]
    old["lines"] = [ln[:5] for ln in old["lines"]]
    token = signing.dumps(old, salt="orders.quote", compress=True)
    base, _ = offer_quote()
    assert not check_fingerprint(token, plain) and not check_fingerprint(token, base)
    assert offer_differs(token, plain) is None
    assert offer_differs(token, base) == "changed"


# --- facts seam ---------------------------------------------------------------------------
def test_load_facts_always_and_code_loaders():
    seen = []

    def code_loader(*, coupon_code, customer, now):
        seen.append(("code", coupon_code))
        return "c"

    def always_loader(*, variant_ids, now):
        seen.append(("always", variant_ids))
        return "o"

    with isolated_registry(empty=True):
        register_facts_loader("coupon", code_loader)
        register_facts_loader("offer", always_loader, always=True)
        assert load_facts(coupon_code="", customer=None, now=NOW, variant_ids=[3, 4]) == {
            "offer": "o"
        }
        assert seen == [("always", (3, 4))]
        seen.clear()
        assert load_facts(coupon_code="", customer=None, now=NOW) == {}  # empty cart: no call
        assert seen == []
        out = load_facts(coupon_code=" X ", customer=None, now=NOW, variant_ids=(3,))
        assert out == {"coupon": "c", "offer": "o"} and ("code", "X") in seen


def test_registry_restore_keeps_the_always_flag():
    with isolated_registry(empty=True):
        register_facts_loader("offer", lambda **kw: "o", always=True)
        with isolated_registry():
            register_facts_loader("offer", lambda **kw: "x")  # now a code loader
            assert load_facts(coupon_code="", customer=None, now=NOW, variant_ids=(1,)) == {}
        assert load_facts(coupon_code="", customer=None, now=NOW, variant_ids=(1,)) == {
            "offer": "o"
        }


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_build_context_consumes_items_once_and_an_empty_cart_runs_no_loader():
    from apps.orders.selectors import build_context

    calls = []
    with isolated_registry(empty=True):
        register_facts_loader("offer", lambda **kw: calls.append(kw), always=True)
        ctx = build_context(
            (i for i in [item(7, 1), item(8, 2)]),  # a generator
            delivery_method="standard",
            cap="50100",
            payment_option="A",
        )
        assert calls[0]["variant_ids"] == (7, 8) and "offer" in ctx.facts
        calls.clear()
        build_context([], delivery_method="standard", cap="50100", payment_option="A")
        assert calls == []


# --- placement ----------------------------------------------------------------------------
@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 10)
    return variant


@pytest.fixture
def fake_offer(stocked):
    fake = FakeOffer({stocked.pk: (11, 2, "20.00", "s1", "left")})
    with isolated_registry():
        register_provider("offer", fake)
        register_facts_loader("offer", fake.loader, always=True)
        yield fake


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_place_with_a_split_makes_two_lines_in_quote_order(stocked, fake_offer):
    o = place((stocked, 5)).order
    lines = list(OrderLine.objects.filter(order=o).order_by("position"))
    assert [(ln.position, ln.qty, ln.unit_price, ln.variant_id) for ln in lines] == [
        (0, 2, D("20.00"), stocked.pk),
        (1, 3, D("25.00"), stocked.pk),
    ]
    assert o.subtotal == D("115.00") and o.savings == D("10.00")
    assert VariantStock.objects.get(variant=stocked).reserved == 5  # once per unit
    assert (
        sum(StockReservation.objects.filter(order_line__order=o).values_list("qty", flat=True)) == 5
    )
    assert fake_offer.calls[-1] == ("reserve", [(lines[0].pk, 11)])
    assert_stock_ok()


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_gift_note_is_kept_on_the_first_line_of_a_split_variant_only(stocked, fake_offer):
    from apps.orders import emails

    items = items_of((stocked, 5), gift_note="Auguri!", gift_wrap=True)
    o = place((stocked, 5), items=items).order
    lines = list(OrderLine.objects.filter(order=o).order_by("position"))
    assert [ln.gift_note for ln in lines] == ["Auguri!", ""]
    assert [ln.gift_wrap for ln in lines] == [True, True]
    shown = [r.get("gift_note") for r in emails._lines(o, gift_notes=True)]
    assert [n for n in shown if n] == ["Auguri!"]


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
@pytest.mark.parametrize(
    ("mutate", "reason"),
    [
        (lambda p, v: p.plan.update({v: (11, 2, "19.00", "s1", "left")}), "changed"),
        (lambda p, v: p.plan.update({v: (11, 2, "20.00", "s2", "left")}), "changed"),
        (lambda p, v: p.plan.clear(), "ended"),
    ],
)
def test_offer_edited_or_ended_between_page_and_submit(stocked, fake_offer, mutate, reason):
    from apps.orders.tests.svc import fingerprint_for

    fp = fingerprint_for(
        items_of((stocked, 5)), option="A", delivery="standard", cap="50100", user=None
    )
    mutate(fake_offer, stocked.pk)
    with pytest.raises(OfferChanged) as exc:
        place((stocked, 5), fingerprint=fp)
    assert exc.value.reason == reason and isinstance(exc.value, PriceChanged)
    assert Order.objects.count() == 0 and StockReservation.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_a_price_change_without_offers_stays_price_changed(stocked, fake_offer):
    with pytest.raises(PriceChanged) as exc:
        place((stocked, 5), fingerprint="stale")
    assert not isinstance(exc.value, OfferChanged)


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_coupon_refusal_still_wins_over_the_offer(stocked, fake_offer):
    from apps.orders.tests.svc import fingerprint_for

    coupon = FakeCoupon()
    register_provider("coupon", coupon)
    register_facts_loader("coupon", coupon.loader)
    fp = fingerprint_for(
        items_of((stocked, 5)),
        option="A",
        delivery="standard",
        cap="50100",
        user=None,
        coupon_code="TEN",
    )
    fake_offer.plan.clear()  # the offer ended too
    with pytest.raises(CouponRefused):
        place((stocked, 5), coupon_code="EXPIRED", fingerprint=fp)
    assert Order.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_a_reserve_refusal_rolls_back(stocked, fake_offer):
    fake_offer.fail_reserve = "ended"
    with pytest.raises(OfferChanged):
        place((stocked, 5))
    assert Order.objects.count() == 0 and StockReservation.objects.count() == 0
    assert_stock_ok()


# --- cart view ----------------------------------------------------------------------------
def _cart_with(stocked, qty):
    from types import SimpleNamespace

    from django.contrib.auth.models import AnonymousUser

    cart = selectors.current_cart(SimpleNamespace(user=AnonymousUser(), session={}), create=True)
    services.add_item(cart, stocked.pk, qty)
    return cart


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_cart_view_aggregates_the_parts_of_a_split(stocked, fake_offer):
    view = selectors.cart_view(_cart_with(stocked, 5))
    assert len(view.lines) == 1 and view.count == 5
    ln = view.lines[0]
    assert ln.qty == 5 and ln.line_total == D("115.00")
    assert [
        (p.qty, p.unit_price, p.list_price, p.line_total, p.on_offer, p.offer_split)
        for p in ln.parts
    ] == [
        (2, D("20.00"), D("25.00"), D("40.00"), True, "left"),
        (3, D("25.00"), D("25.00"), D("75.00"), False, ""),
    ]
    assert ln.unit_price == D("20.00") and ln.list_price == D("25.00")
    assert ln.on_offer and ln.offer_split == "left"
    assert view.quote.subtotal == D("115.00")


@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_cart_view_unsplit_line_has_one_part(stocked):
    ln = selectors.cart_view(_cart_with(stocked, 2)).lines[0]
    assert len(ln.parts) == 1 and not ln.on_offer and ln.offer_split == ""
    assert ln.line_total == ln.parts[0].line_total == D("50.00")


# --- reorder ------------------------------------------------------------------------------
@pytest.mark.django_db
@pytest.mark.usefixtures("shop_ready")
def test_reorder_groups_a_split_order_into_one_cart_item(owner, stocked, settings):
    settings.STOREFRONT_CART_ENABLED = True
    me = make_customer()
    order = make_order(user=me, email=me.email)
    make_line(order, stocked, qty=2, position=0, unit_price=D("20.00"))
    make_line(order, stocked, qty=3, position=1, unit_price=D("25.00"))
    result = reorder_into_cart(order=order, user=me)
    assert len(result.added) == 1 and not result.skipped
    assert CartItem.objects.get(cart__user=me).qty == 5
