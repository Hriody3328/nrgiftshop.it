"""Offer selectors: OF1, OF24, OF25, OF26, OF27, OF32, A7, A8, A18 and the list / counts pair."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.marketing import offer_selectors as sel
from apps.marketing.models import OfferLine
from apps.marketing.services import offers
from apps.marketing.tests.offer_helpers import line, make_offer
from apps.marketing.tests.test_offer_services import base
from apps.orders.models import OrderLineCost
from apps.orders.pin import pin_for
from apps.orders.services import ledger, lifecycle
from apps.orders.tests.svc import confirmed_c, place, stock_up
from apps.stock.services.adjustments import adjust_stock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def test_display_status_boundaries():
    now = timezone.now()
    assert (
        sel.display_status(now + timedelta(seconds=1), now + timedelta(days=1), now) == "scheduled"
    )
    assert sel.display_status(now, now + timedelta(days=1), now) == "active"
    assert sel.display_status(now - timedelta(days=1), now, now) == "ended"


# --- offer_prices (OF25) ----------------------------------------------------------------------
def test_offer_prices_one_query_for_a_page_and_none_for_nothing(
    owner, stocked, variant2, django_assert_num_queries
):
    stock_up(owner, variant2, 5)
    offer = make_offer(owner, line(stocked, qty=5), line(variant2, qty=2, type="amount", value="5"))
    with django_assert_num_queries(1):
        prices = sel.offer_prices([stocked.pk, variant2.pk, 999999])
    p = prices[stocked.pk]
    assert (p.offer_id, p.price, p.list_price, p.pct, p.left) == (
        offer.pk,
        D("20.00"),
        D("25.00"),
        20,
        5,
    )
    assert (
        p.offer_slug == "christmas" and p.title("en") == "Christmas" and p.title("it") == "Natale"
    )
    assert prices[variant2.pk].price == D("20.00") and 999999 not in prices
    with django_assert_num_queries(0):
        assert sel.offer_prices([]) == {}


def count_stock(owner, variant, counted: int, was: int = 20) -> None:
    adjust_stock(
        actor=owner, variant_id=variant.pk, mode="count", expected_on_hand=was,
        note="recount", counted=counted,
    )  # fmt: skip


def test_offer_prices_left_is_capped_by_free_stock_and_zero_means_absent(owner, stocked):
    make_offer(owner, line(stocked, qty=20))
    count_stock(owner, stocked, 3)
    assert sel.offer_prices([stocked.pk])[stocked.pk].left == 3
    count_stock(owner, stocked, 0, was=3)
    assert sel.offer_prices([stocked.pk]) == {}


def test_offer_prices_skip_a_sold_out_line_a_guarded_price_and_other_windows(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=2, type="fixed", value="10"))
    ol = offer.lines.get()
    OfferLine.objects.filter(pk=ol.pk).update(sold_qty=2)
    assert sel.offer_prices([stocked.pk]) == {}  # sold out: the normal price
    OfferLine.objects.filter(pk=ol.pk).update(sold_qty=0)
    assert stocked.pk in sel.offer_prices([stocked.pk])
    type(stocked).objects.filter(pk=stocked.pk).update(price=D("9.00"))  # OF3 guard
    assert sel.offer_prices([stocked.pk]) == {}
    type(stocked).objects.filter(pk=stocked.pk).update(price=D("25.00"))
    now = timezone.now()
    assert sel.offer_prices([stocked.pk], now - timedelta(days=1)) == {}  # before it started
    assert sel.offer_prices([stocked.pk], offer.ends_at) == {}  # ends_at is exclusive


# --- active_offers (A8) -----------------------------------------------------------------------
def test_active_offers_shape_order_and_one_query(
    owner, stocked, variant2, make_product, django_assert_num_queries
):
    p3 = make_product("Garofano").variants.get()
    stock_up(owner, p3, 5)
    stock_up(owner, variant2, 5)
    soon = timezone.now() + timedelta(days=1)
    a = make_offer(owner, line(stocked, qty=5, value="10"), title_en="Low", priority=0)
    b = make_offer(owner, line(variant2, qty=5, value="30"), title_en="High", priority=5)
    c = make_offer(owner, line(p3, qty=5, value="20"), title_en="Early", priority=5, ends_at=soon)
    with django_assert_num_queries(1):
        found = sel.active_offers()
    assert [o.id for o in found] == [c.pk, b.pk, a.pk]  # priority desc, then ends_at asc
    top = found[1]
    assert (top.slug, top.max_pct, top.title("en"), top.banner_desktop_url) == (
        "high",
        30,
        "High",
        "",
    )
    assert top.ends_at == b.ends_at and top.subtitle("it") == ""


def test_active_offers_leaves_out_sold_out_ended_and_scheduled(
    owner, stocked, variant2, make_product
):
    stock_up(owner, variant2, 5)
    sold_out = make_offer(owner, line(stocked, qty=1), title_en="Gone")
    OfferLine.objects.filter(offer=sold_out).update(sold_qty=1)
    offers.create_offer(actor=owner, data=base(line(variant2)))  # scheduled
    assert sel.active_offers() == ()
    third = make_product("Garofano").variants.get()
    stock_up(owner, third, 5)
    ended = make_offer(owner, line(third), title_en="Past")
    offers.end_now(ended.pk, actor=owner)
    assert sel.active_offers() == ()


# --- hidden_product_ids (OF24) ----------------------------------------------------------------
def test_hide_when_sold_out_needs_every_buyable_variant_sold_out(owner, make_product):
    from apps.catalogue.models import OptionValue, ProductOption

    p = make_product("Cesto")
    v1 = p.variants.get()
    option = ProductOption.objects.create(product=p, position=1, name_it="Taglia")
    small, large = (OptionValue.objects.create(option=option, value_it=n) for n in ("S", "L"))
    type(v1).objects.filter(pk=v1.pk).update(value1=small)
    v2 = type(v1).objects.create(
        product=p, sku="NR-99002", price=D("30.00"), active=True, value1=large
    )
    stock_up(owner, v1, 5)
    stock_up(owner, v2, 5)
    offer = make_offer(owner, line(v1, qty=2), line(v2, qty=2), hide_when_sold_out=True)
    assert sel.hidden_product_ids() == frozenset()
    OfferLine.objects.filter(offer=offer, variant=v1).update(sold_qty=2)
    assert sel.hidden_product_ids() == frozenset()  # v2 still has offer qty
    OfferLine.objects.filter(offer=offer, variant=v2).update(reserved_qty=2)
    assert sel.hidden_product_ids() == frozenset({p.pk})
    type(offer).objects.filter(pk=offer.pk).update(hide_when_sold_out=False)
    assert sel.hidden_product_ids() == frozenset()


def test_an_inactive_variant_outside_the_offer_does_not_keep_a_product_visible(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=1), hide_when_sold_out=True)
    OfferLine.objects.filter(offer=offer).update(sold_qty=1)
    assert sel.hidden_product_ids() == frozenset({stocked.product_id})


# --- offer_for_product ------------------------------------------------------------------------
def test_offer_for_product(owner, stocked, variant2):
    assert sel.offer_for_product(stocked.product_id) is None
    offer = make_offer(owner, line(stocked, qty=1, value="40"))
    found = sel.offer_for_product(stocked.product_id)
    assert (found.offer_id, found.max_pct, found.slug, found.ends_at) == (
        offer.pk, 40, "christmas", offer.ends_at,
    )  # fmt: skip
    assert sel.offer_for_product(variant2.product_id) is None


# --- list and counts --------------------------------------------------------------------------
@pytest.fixture
def mixed(owner, make_product):
    variants = []
    for n in ("A1", "B2", "C3", "D4"):
        v = make_product(n).variants.get()
        stock_up(owner, v, 5)
        variants.append(v)
    active = make_offer(owner, line(variants[0], qty=2), title_en="Winter sale", title_it="Saldi")
    ended = make_offer(owner, line(variants[1], qty=2), title_en="Autumn", title_it="Autunno")
    offers.end_now(ended.pk, actor=owner)
    scheduled = offers.create_offer(
        actor=owner, data=base(line(variants[2]), title_en="Spring", title_it="Primavera")
    )
    return active, ended, scheduled


@pytest.mark.parametrize("q", ["", "winter", "AUTUMN", "primavera", "zzz", "spring"])
def test_status_counts_equal_what_the_list_filters_return(mixed, q):
    now = timezone.now()
    counts = sel.offer_status_counts(q=q, now=now)
    assert counts[""] == sel.offer_list(q=q, now=now).count()
    for status in sel.STATUSES:
        assert counts[status] == sel.offer_list(q=q, status=status, now=now).count()


def test_list_filters_and_annotations(mixed, django_assert_num_queries):
    active, ended, scheduled = mixed
    now = timezone.now()
    assert [o.pk for o in sel.offer_list(status="active", now=now)] == [active.pk]
    assert [o.pk for o in sel.offer_list(status="ended", now=now)] == [ended.pk]
    assert [o.pk for o in sel.offer_list(status="scheduled", now=now)] == [scheduled.pk]
    assert sel.offer_list(status="bogus", now=now).count() == 3  # unknown filter: no filter
    with django_assert_num_queries(1):
        rows = list(sel.offer_list(now=now))
    assert rows[0].pk == scheduled.pk  # newest start first
    row = next(r for r in rows if r.pk == active.pk)
    assert (row.line_count, row.offer_qty_total, row.reserved_total, row.sold_total) == (1, 2, 0, 0)
    with django_assert_num_queries(1):
        sel.offer_status_counts(q="x", now=now)


# --- detail (R18) -----------------------------------------------------------------------------
def test_detail_numbers_and_the_owner_only_margin(owner, staff, stocked, variant2):
    stock_up(owner, variant2, 5)
    offer = make_offer(owner, line(stocked, qty=6), line(variant2, qty=3, type="fixed", value="10"))
    o = confirmed_c(owner, staff, stocked, qty=2)  # 2 reserved on the first line
    ledger.record_staff_payment(o, method="cash", amount=o.total, actor=staff)
    lifecycle.ready(o, actor=staff)
    o.refresh_from_db()
    lifecycle.deliver(o, actor=staff, pin=pin_for(o.pk, o.pin_version))  # consumed
    place((stocked, 1), ip="i2", session="s2")  # 1 reserved
    detail = sel.offer_detail(offer.pk, include_margin=True)
    assert detail.status == "active" and detail.has_uses and detail.loaded_at
    first = next(r for r in detail.lines if r.variant_id == stocked.pk)
    assert (first.offer_qty, first.reserved, first.sold, first.left) == (6, 1, 2, 3)
    assert (first.price, first.offer_price, first.pct, first.has_uses) == (
        D("25.00"), D("20.00"), 20, True,
    )  # fmt: skip
    cost = OrderLineCost.objects.get(order_line__offer_use__state="consumed")
    assert first.margin == cost.profit
    second = next(r for r in detail.lines if r.variant_id == variant2.pk)
    assert (second.left, second.has_uses, second.margin) == (3, False, D("0.00"))
    assert (detail.offer_qty, detail.reserved, detail.sold, detail.left) == (9, 1, 2, 6)
    assert detail.margin == cost.profit
    staff_view = sel.offer_detail(offer.pk)  # staff never see cost
    assert staff_view.margin is None and all(r.margin is None for r in staff_view.lines)
    assert sel.offer_detail(999999) is None


def test_detail_shows_no_offer_price_when_the_price_moved_above_the_offer(owner, stocked):
    offer = make_offer(owner, line(stocked, qty=1, type="fixed", value="10"))
    type(stocked).objects.filter(pk=stocked.pk).update(price=D("9.00"))
    row = sel.offer_detail(offer.pk).lines[0]
    assert row.offer_price is None and row.pct == 0 and row.price == D("9.00")


# --- form pickers -----------------------------------------------------------------------------
def test_pickers_give_variants_with_price_and_free_stock(
    owner, stocked, variant2, make_product, django_assert_num_queries
):
    stock_up(owner, variant2, 5)  # activates the product
    block = sel.product_lines(stocked.product_id)
    assert (block.name, block.category_name) == ("Rosa", "Fiori")
    [v] = block.variants
    assert (v.variant_id, v.price, v.available, v.label) == (stocked.pk, D("25.00"), 20, "")
    assert sel.product_lines(999999) is None
    with django_assert_num_queries(3):
        found = sel.search_products("ros")
    assert [p.name for p in found] == ["Rosa"]
    assert sel.search_products("r") == [] and sel.search_products("zz") == []
    cat_id = stocked.product.category_id
    names = [p.name for p in sel.category_lines(cat_id)]
    assert names == ["Rosa", "Tulipano"]
    for i in range(sel.CATEGORY_LIMIT + 5):
        make_product(f"Extra {i:02d}")
    type(stocked.product).objects.update(active=True)
    assert len(sel.category_lines(cat_id)) == sel.CATEGORY_LIMIT  # A18
    assert len(sel.category_lines(cat_id, limit=3)) == 3
    type(stocked).objects.filter(pk=stocked.pk).update(active=False)
    assert sel.product_lines(stocked.product_id).variants == ()  # inactive variants are not offered


# --- OT05: the facts loader --------------------------------------------------------------------
def test_facts_loader_one_query_with_ids_none_without_and_window_edges(
    owner, stocked, variant2, django_assert_num_queries
):
    from apps.marketing.offer_facts import load_offer_facts

    stock_up(owner, variant2, 5)
    offer = make_offer(owner, line(stocked, qty=5), max_qty_per_order=2)
    offers.create_offer(actor=owner, data=base(line(variant2)))  # scheduled: not a fact yet
    now = timezone.now()
    with django_assert_num_queries(1):
        facts = load_offer_facts(variant_ids=(stocked.pk, variant2.pk), now=now)
    assert set(facts) == {stocked.pk}
    f = facts[stocked.pk]
    ol = offer.lines.get()
    assert (f.offer_line_id, f.offer_id, f.left, f.max_per_order, f.value) == (
        ol.pk, offer.pk, 5, 2, D("20.00"),
    )  # fmt: skip
    assert f.stamp == ol.updated_at.isoformat() and f.ends_at == offer.ends_at
    with django_assert_num_queries(0):
        assert load_offer_facts(variant_ids=(), now=now) == {}
    assert load_offer_facts(variant_ids=(stocked.pk,), now=offer.ends_at) == {}  # exclusive end
    assert load_offer_facts(variant_ids=(stocked.pk,), now=ol.starts_at) != {}  # inclusive start
    OfferLine.objects.filter(pk=ol.pk).update(sold_qty=5)
    assert load_offer_facts(variant_ids=(stocked.pk,), now=now) == {}  # nothing left


def test_build_context_adds_exactly_one_offer_query_and_none_for_an_empty_basket(owner, stocked):
    from apps.orders.pricing import QuoteItem
    from apps.orders.selectors import build_context

    make_offer(owner, line(stocked, qty=5))
    items = [QuoteItem(stocked.pk, 1)]

    def ctx(items):
        return build_context(items, delivery_method="standard", cap="50100", payment_option="A")

    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as with_offer:
        ctx(items)
    assert sum("marketing_offerline" in q["sql"] for q in with_offer.captured_queries) == 1
    with CaptureQueriesContext(connection) as empty:
        ctx([])
    assert not any("marketing_offerline" in q["sql"] for q in empty.captured_queries)


def test_active_offers_skips_a_line_whose_product_is_inactive(owner, stocked):
    from apps.catalogue.models import Product

    make_offer(owner, line(stocked, qty=5))
    assert len(sel.active_offers()) == 1
    Product.objects.filter(pk=stocked.product_id).update(active=False)
    assert sel.active_offers() == ()


def test_active_offers_skips_an_inactive_variant_or_category(owner, stocked):
    from apps.catalogue.models import Category, Variant

    make_offer(owner, line(stocked, qty=5))
    Variant.objects.filter(pk=stocked.pk).update(active=False)
    assert sel.active_offers() == ()
    Variant.objects.filter(pk=stocked.pk).update(active=True)
    assert len(sel.active_offers()) == 1
    Category.objects.filter(pk=stocked.product.category_id).update(active=False)
    assert sel.active_offers() == ()


def test_pick_products_can_include_an_inactive_variant(owner, stocked):
    from apps.catalogue.models import Product, Variant

    Variant.objects.filter(pk=stocked.pk).update(active=False)
    qs = Product.objects.filter(pk=stocked.product_id)
    assert sel.pick_products(qs)[0].variants == ()
    shown = sel.pick_products(qs, include_variant_ids=[stocked.pk])[0].variants
    assert [(v.variant_id, v.inactive) for v in shown] == [(stocked.pk, True)]
