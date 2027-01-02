"""The title and the removable filter tags of the shop page, and the four steps of an order."""

from decimal import Decimal

import pytest
from django.http import QueryDict
from django.utils import timezone, translation

from apps.storefront.order_progress import progress_steps
from apps.storefront.selectors.shop import FacetOption, Facets, ShopQuery
from apps.storefront.shop_filters import filter_tags, shop_title


@pytest.fixture(autouse=True)
def english():
    with translation.override("en"):
        yield


def opt(slug: str, name: str) -> FacetOption:
    return FacetOption(slug=slug, name=name, count=1, selected=True)


FACETS = Facets(
    cats=[opt("fiori", "Flowers"), opt("casa", "Home")],
    occs=[],
    pers=[],
    prices=[opt("0-25", "€0-25")],
    new_count=1,
    offers=[opt("inverno", "Winter")],
)


def test_each_tag_removes_only_its_own_filter_and_the_page_number():
    params = QueryDict("cat=fiori&cat=casa&price=0-25&new=1&page=3&sort=best&min=")
    query = ShopQuery(cats=("fiori", "casa"), price="0-25", new=True)
    tags = {t.label: t.href for t in filter_tags(query, FACETS, params)}
    assert tags == {
        "Flowers": "?cat=casa&price=0-25&new=1&sort=best",
        "Home": "?cat=fiori&price=0-25&new=1&sort=best",
        "€0-25": "?cat=fiori&cat=casa&new=1&sort=best",
        "New arrivals": "?cat=fiori&cat=casa&price=0-25&sort=best",
    }


def test_unknown_slugs_get_no_tag_and_a_custom_price_is_one_tag():
    query = ShopQuery(cats=("gone",), min_price=Decimal("10"), max_price=Decimal("30"))
    tags = filter_tags(query, FACETS, QueryDict("cat=gone&min=10&max=30"))
    assert [(t.label, t.href) for t in tags] == [("€10.00 - €30.00", "?cat=gone")]
    low = filter_tags(ShopQuery(min_price=Decimal("10")), FACETS, QueryDict("min=10"))
    high = filter_tags(ShopQuery(max_price=Decimal("30")), FACETS, QueryDict("max=30"))
    assert [low[0].label, high[0].label] == ["From €10.00", "Up to €30.00"]


@pytest.mark.parametrize(
    ("query", "title"),
    [
        (ShopQuery(), "Shop"),
        (ShopQuery(cats=("fiori",)), "Flowers"),
        (ShopQuery(cats=("fiori", "casa")), "Shop"),
        (ShopQuery(offer="inverno"), "Winter"),
        (ShopQuery(q="rosa", cats=("fiori",)), "Search results"),
    ],
)
def test_the_title_names_the_only_choice(query, title):
    assert shop_title(query, FACETS) == title


def test_a_search_text_is_escaped_in_its_tag(client, db):
    html = client.get("/en/shop/", {"q": "<b>x</b>"}).text
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html


def test_order_steps_follow_the_status_and_the_delivery_method():
    now = timezone.now()
    steps = progress_steps("shipped", "standard", [{"type": "placed", "at": now}])
    assert [(s.label, s.done, s.current) for s in steps] == [
        ("Received", True, False),
        ("Confirmed", True, False),
        ("Shipped", True, True),
        ("Delivered", False, False),
    ]
    assert [s.at for s in steps] == [now, None, None, None]
    assert progress_steps("new", "pickup", [])[2].label == "Ready for pickup"
    assert progress_steps("cancelled", "standard", []) == []
