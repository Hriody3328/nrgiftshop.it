"""plan-003 WP2: shop filters, faceted counts, sorting, paging, forms (F-shop1..4, V1, S6)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.catalogue.models import Category, Occasion, Product, Recipient, Variant
from apps.catalogue.services import products
from apps.stock.services._common import SYSTEM
from apps.stock.services.purchases import LineInput, receive_purchase
from apps.storefront.forms import ShopFilterForm, SuggestForm, WishlistIdsForm
from apps.storefront.selectors.shop import (
    PER_PAGE,
    ShopQuery,
    shop_page,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def cats(db):
    return {
        "fiori": Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers", sort=1),
        "box": Category.objects.create(slug="box", name_it="Box", name_en="Boxes", sort=2),
    }


@pytest.fixture
def occs(db):
    return {
        "natale": Occasion.objects.create(slug="natale", name_it="Natale", name_en="Xmas", sort=1),
        "nozze": Occasion.objects.create(slug="nozze", name_it="Nozze", name_en="Wedding", sort=2),
    }


@pytest.fixture
def pers(db):
    return {"lei": Recipient.objects.create(slug="lei", name_it="Lei", name_en="Her", sort=1)}


@pytest.fixture
def make_live(owner, cats):
    def _make(
        name,
        *,
        price="10.00",
        qty=5,
        category="fiori",
        occasions=(),
        recipients=(),
        is_new=False,
        pin=False,
        age_days=100,
        active=True,
    ) -> Product:
        product = products.create_product(
            actor=owner,
            category=cats[category],
            name_it=name,
            price=Decimal(price),
            occasions=list(occasions),
            recipients=list(recipients),
        )
        Product.objects.filter(pk=product.pk).update(
            active=active,
            is_new=is_new,
            is_bestseller_pin=pin,
            created_at=timezone.now() - timedelta(days=age_days),
        )
        variant = Variant.objects.get(product=product)
        Variant.objects.filter(pk=variant.pk).update(active=True)
        if qty:
            receive_purchase(
                actor=SYSTEM,
                entry_key=uuid.uuid4(),
                supplier_id=None,
                date=timezone.localdate(),
                lines=[LineInput(variant.pk, qty, Decimal("1.00"))],
            )
        return product

    return _make


def _names(result):
    return [c.card.name for c in result.cards]


def _counts(options):
    return {o.slug: o.count for o in options}


# F-shop1
def test_category_counts_ignore_own_group_but_occasion_counts_apply_it(make_live, occs):
    make_live("Rosa", category="fiori", occasions=[occs["natale"]])
    make_live("Tulipano", category="fiori")
    make_live("Cesto", category="box", occasions=[occs["natale"]])
    result = shop_page(ShopQuery(cats=("fiori",)), lang="it")
    assert result.total == 2
    assert _counts(result.facets.cats) == {"fiori": 2, "box": 1}  # ignores its own filter
    assert _counts(result.facets.occs) == {"natale": 1, "nozze": 0}  # applies cat=fiori


def test_price_buckets_are_exact_at_boundaries(make_live):
    for name, price in [
        ("A", "24.99"),
        ("B", "25.00"),
        ("C", "50.00"),
        ("D", "99.99"),
        ("E", "100"),
    ]:
        make_live(name, price=price)
    facets = shop_page(ShopQuery(), lang="it").facets
    assert _counts(facets.prices) == {"0-25": 1, "25-50": 1, "50-100": 2, "100-": 1}
    in_25_50 = shop_page(ShopQuery(price="25-50"), lang="it")
    assert sorted(_names(in_25_50)) == ["B"]  # 25.00 is in 25-50, 50.00 is not
    # the price facet ignores the price filter itself
    assert _counts(in_25_50.facets.prices) == {"0-25": 1, "25-50": 1, "50-100": 2, "100-": 1}


def test_custom_price_range_is_inclusive(make_live):
    for name, price in [("A", "10"), ("B", "20"), ("C", "30")]:
        make_live(name, price=price)
    result = shop_page(ShopQuery(min_price=Decimal("20"), max_price=Decimal("30")), lang="it")
    assert sorted(_names(result)) == ["B", "C"]


def test_m2m_filters_make_no_duplicates(make_live, occs, pers):
    make_live("Rosa", occasions=[occs["natale"], occs["nozze"]], recipients=[pers["lei"]])
    both = shop_page(ShopQuery(occs=("natale", "nozze")), lang="it")
    assert both.total == 1 and _names(both) == ["Rosa"]
    assert _counts(both.facets.occs) == {"natale": 1, "nozze": 1}
    assert _counts(both.facets.pers) == {"lei": 1}
    no_filter = shop_page(ShopQuery(), lang="it")
    assert no_filter.total == 1 and _counts(no_filter.facets.cats)["fiori"] == 1


def test_new_filter_and_count(make_live):
    make_live("Old", age_days=100)
    make_live("Flagged", is_new=True)
    make_live("Recent", age_days=2)
    result = shop_page(ShopQuery(new=True), lang="it")
    assert sorted(_names(result)) == ["Flagged", "Recent"]
    assert result.facets.new_count == 2  # ignores its own filter, applies the others
    assert shop_page(ShopQuery(), lang="it").facets.new_count == 2


def test_search_matches_name_short_and_category(make_live, cats):
    p = make_live("Candela profumata")
    Product.objects.filter(pk=p.pk).update(short_en="Scented candle")
    make_live("Rosa", category="box")
    assert _names(shop_page(ShopQuery(q="cand"), lang="it")) == ["Candela profumata"]
    assert _names(shop_page(ShopQuery(q="SCENTED"), lang="it")) == ["Candela profumata"]
    assert _names(shop_page(ShopQuery(q="boxes"), lang="en")) == ["Rosa"]
    assert shop_page(ShopQuery(q="zzz"), lang="it").total == 0


def test_hidden_products_never_listed_or_counted(make_live):
    make_live("Visible")
    make_live("Off", active=False)
    inactive_cat = Category.objects.create(slug="off", name_it="Off", active=False)
    p = make_live("InOffCat")
    Product.objects.filter(pk=p.pk).update(category=inactive_cat)
    result = shop_page(ShopQuery(), lang="it")
    assert _names(result) == ["Visible"] and result.total == 1
    assert "off" not in _counts(result.facets.cats)
    assert sum(_counts(result.facets.cats).values()) == 1


# F-shop2
def test_sorts(make_live):
    make_live("Cheap", price="5", age_days=50)
    make_live("Dear", price="90", age_days=40)
    make_live("Fresh", price="30", is_new=True, age_days=1)
    make_live("Pinned", price="20", pin=True, age_days=60)
    make_live("Gone", price="1", qty=0, pin=True, age_days=70)

    def order(sort):
        return _names(shop_page(ShopQuery(sort=sort), lang="it"))

    assert order("price") == ["Gone", "Cheap", "Pinned", "Fresh", "Dear"]
    assert order("-price") == ["Dear", "Fresh", "Pinned", "Cheap", "Gone"]
    assert order("new")[0] == "Fresh"
    assert order("featured") == ["Pinned", "Fresh", "Cheap", "Dear", "Gone"]  # sold out last
    assert order("best")[0] == "Pinned" and order("best")[-1] == "Gone"


def test_best_sellers_follow_units_sold(make_live):
    from apps.orders.tests.factories import make_line, make_order

    make_live("Aaa")
    b = make_live("Bbb")
    make_line(
        make_order(status="delivered", created_at=timezone.now()),
        Variant.objects.get(product=b),
        qty=3,
    )
    assert _names(shop_page(ShopQuery(sort="best"), lang="it")) == ["Bbb", "Aaa"]


# F-shop4
def test_pages_and_show_more(make_live):
    for i in range(PER_PAGE + 5):
        make_live(f"P{i:02d}", qty=1)
    full1 = shop_page(ShopQuery(sort="price"), lang="it")
    assert len(full1.cards) == PER_PAGE and full1.has_next and full1.total == PER_PAGE + 5
    full2 = shop_page(ShopQuery(sort="price", page=2), lang="it")
    assert len(full2.cards) == PER_PAGE + 5 and not full2.has_next
    only2 = shop_page(ShopQuery(sort="price", page=2), lang="it", only_page=True)
    assert len(only2.cards) == 5 and only2.facets is None and not only2.has_next
    assert _names(only2) == _names(full2)[PER_PAGE:]


def test_page_beyond_the_end_is_empty_not_an_error(make_live):
    make_live("Solo")
    result = shop_page(ShopQuery(page=10), lang="it", only_page=True)
    assert result.cards == [] and not result.has_next


# V1
def test_query_count_does_not_depend_on_product_count(make_live, occs):
    def count() -> int:
        with CaptureQueriesContext(connection) as ctx:
            shop_page(ShopQuery(cats=("fiori",), sort="featured"), lang="en")
        return len(ctx)

    for i in range(5):
        make_live(f"A{i}", occasions=[occs["natale"]])
    small = count()
    for i in range(35):
        make_live(f"B{i}", occasions=[occs["nozze"]])
    assert count() == small
    assert small <= 12  # 11 before plan-010; + hidden-by-offer ids and one offer_prices call (A9)


def test_facets_no_distinct_in_count_queries(make_live, occs):
    make_live("Rosa", occasions=[occs["natale"]])
    with CaptureQueriesContext(connection) as ctx:
        shop_page(ShopQuery(), lang="it")
    assert not any("DISTINCT" in q["sql"].upper() for q in ctx.captured_queries)


# F-shop3 / S6
def test_filter_form_drops_bad_values():
    data = QueryDict(
        "cat=<script>&cat=ok-slug&cat=OK-slug&occ="
        + ",".join(f"s{i}" for i in range(50))
        + "&price=x&min=abc&max=-4&page=999&sort=evil&new=maybe&q="
        + "a" * 200
    )
    q = ShopFilterForm(data).to_query()
    assert q.cats == ("ok-slug",)
    assert len(q.occs) == 20
    assert q.price == "" and q.min_price is None and q.max_price is None
    assert q.page == 10 and q.sort == "featured" and q.new is False
    assert len(q.q) == 80


def test_filter_form_comma_lists_price_and_swap():
    q = ShopFilterForm(
        QueryDict("cat=a,b&cat=c&price=25-50&min=30&max=20&new=1&page=3&sort=-price")
    ).to_query()
    assert q.cats == ("a", "b", "c")
    assert q.price == ""  # the custom range replaces the bucket
    assert (q.min_price, q.max_price) == (Decimal("20.00"), Decimal("30.00"))
    assert q.new and q.page == 3 and q.sort == "-price"
    assert ShopFilterForm(QueryDict("price=25-50")).to_query().price == "25-50"
    assert ShopFilterForm(QueryDict("page=0")).to_query().page == 1


def test_filter_form_never_raises_on_odd_input():
    for raw in ["page=%00", "min=1e999", "max=NaN", "min=%FF", "q=%0d%0a", "cat=%E0%A4%A"]:
        ShopFilterForm(QueryDict(raw)).to_query()


def test_wishlist_ids_form():
    def ids(raw):
        return WishlistIdsForm(QueryDict(f"ids={raw}")).id_list()

    assert ids("3,1,2") == [3, 1, 2]
    assert ids("1,x,2,2,-5,0,3.5, 7 ,,") == [1, 2, 7]
    assert ids(",".join(str(i) for i in range(1, 151))) == list(range(1, 101))
    assert ids("") == [] and WishlistIdsForm(QueryDict("")).id_list() == []


def test_suggest_form_normalises():
    assert SuggestForm(QueryDict("q=%20%20ro%0Asa%20")).text() == "ro sa"
    assert SuggestForm(QueryDict("")).text() == ""
