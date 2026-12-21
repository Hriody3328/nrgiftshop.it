"""Stock list, stock card, movements, pager preference and the products-table stock column
(plan-004 Build A: V1, V7, V10, V11, V12)."""

import re

import pytest
from django.urls import reverse

from apps.catalogue.models import Product, Variant
from apps.portal import menu
from apps.stock.tests.reservation_helpers import hold_stock

from .stock_fixtures import *  # noqa: F403
from .stock_fixtures import COST

pytestmark = pytest.mark.django_db

LIST = "/portal/stock/"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)
HX_ON = re.compile(r"\shx-on[:\-]", re.I)


def card_url(v) -> str:
    return f"/portal/stock/v/{v.pk}/"


def live(*variants):
    Product.objects.filter(variants__in=variants).update(active=True)
    Variant.objects.filter(pk__in=[v.pk for v in variants]).update(active=True)


# ---- V1 role matrix -----------------------------------------------------------------------------


@pytest.mark.parametrize("path", [LIST, "/portal/stock/v/1/", "/portal/stock/v/1/movements/"])
def test_anonymous_goes_to_login(client, path):
    response = client.get(path)
    assert response.status_code == 302
    assert "/accounts/login/" in response["Location"]


def test_customer_gets_403(customer_client):
    assert customer_client.get(LIST).status_code == 403


def test_per_page_pref_is_post_only_and_role_gated(client, customer_client, owner_client):
    url = "/portal/stock/per-page/"
    assert client.post(url, {"key": "stock", "per_page": "50"}).status_code == 302
    assert customer_client.post(url, {"key": "stock", "per_page": "50"}).status_code == 403
    assert owner_client.get(url).status_code == 405


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_lists_and_card_open_for_both_roles(request, who, variant):
    client = request.getfixturevalue(who)
    assert client.get(LIST).status_code == 200
    assert client.get(card_url(variant)).status_code == 200
    assert client.get(card_url(variant) + "movements/").status_code == 200


def test_unknown_variant_is_404(owner_client):
    assert owner_client.get("/portal/stock/v/999999/").status_code == 404
    assert owner_client.get("/portal/stock/v/999999/movements/").status_code == 404


# ---- list content, chips, search ----------------------------------------------------------------


def test_owner_sees_value_and_total_staff_never(
    owner, owner_client, staff_client, variant, receive
):
    live(variant)
    receive(owner, (variant, 4, COST))
    mine = owner_client.get(LIST).content.decode()
    assert "€69.24" in mine  # 4 x 17.31, the row value and the total
    assert "stock value at cost" in mine
    theirs = staff_client.get(LIST).content.decode()
    assert "69.24" not in theirs and COST not in theirs
    assert "€" not in theirs  # no money at all
    assert "stock value" not in theirs.lower()


def test_chips_filter_low_out_never(owner, owner_client, make_product, receive):
    a, b, c, d = (make_product(n).variants.get() for n in ("Alfa", "Beta", "Gamma", "Delta"))
    live(a, b, c, d)
    receive(owner, (a, 10, "1.00"), (b, 2, "1.00"), (c, 1, "1.00"))
    Variant.objects.filter(pk=b.pk).update(low_stock_threshold=3)

    hold_stock(c, 1)  # all reserved -> sold out

    def names(show):
        html = owner_client.get(LIST, {"show": show}).content.decode()
        return sorted(re.findall(r"s-name\">([^<]+)<", html))

    assert names("low") == ["Beta"]
    assert names("out") == ["Gamma"]
    assert names("never") == ["Delta"]
    assert names("") == ["Alfa", "Beta", "Delta", "Gamma"]
    html = owner_client.get(LIST, {"show": "low"}).content.decode()
    assert re.search(r'class="s-stat is-low on"[^>]*aria-current="true"', html)
    assert len(re.findall(r'class="s-stat [^"]*"[^>]*aria-current="true"', html)) == 1


def _stat_cards(html: str) -> dict[str, str]:
    """key -> count shown on each filter card (a link) above the stock list."""
    cards = re.findall(r'<a class="s-stat is-([a-z_]+)[^"]*".*?class="s-stat-n">(\d+)<', html, re.S)
    return dict(cards)


def test_status_cards_show_counts_for_the_current_search(
    owner, owner_client, staff_client, make_product, receive
):
    a, b, c, d = (make_product(n).variants.get() for n in ("Alfa", "Beta", "Gamma", "Delta"))
    live(a, b, c, d)
    receive(owner, (a, 10, "1.00"), (b, 2, "1.00"), (c, 1, "1.00"))
    Variant.objects.filter(pk=b.pk).update(low_stock_threshold=3)
    hold_stock(c, 1)

    html = owner_client.get(LIST).content.decode()
    assert "{#" not in html and "#}" not in html  # no template comment leaks onto the page
    assert _stat_cards(html) == {"all": "4", "low": "1", "out": "1", "never": "1", "rate_up": "0"}
    # the owner's stock value is the first box, in place of the old big summary
    assert 'class="s-stat is-value"' in html and "stock value at cost" in html
    assert "s-summary" not in html
    assert 'href="/portal/stock/?show=low"' in html  # a tap on a card filters the list
    # the cards count inside the search, whatever card is open
    html = owner_client.get(LIST, {"q": "alfa", "show": "never"}).content.decode()
    assert _stat_cards(html) == {"all": "1", "low": "0", "out": "0", "never": "0", "rate_up": "0"}
    assert re.search(r'class="s-stat is-never on is-zero"[^>]*aria-current="true"', html)
    # staff: the same cards without the owner-only Rate up
    theirs = staff_client.get(LIST).content.decode()
    assert _stat_cards(theirs) == {"all": "4", "low": "1", "out": "1", "never": "1"}
    assert "rate_up" not in theirs


def test_search_by_name_and_sku_and_empty_states(owner_client, variant, make_product):
    live(variant)
    html = owner_client.get(LIST, {"q": "ros"}).content.decode()
    assert "Rosa" in html
    html = owner_client.get(LIST, {"q": variant.sku}).content.decode()
    assert "Rosa" in html
    html = owner_client.get(LIST, {"q": "zzzz"}).content.decode()
    assert "Nothing matches" in html and "Clear filters" in html


def test_empty_shop_message(owner_client):
    assert "No products yet" in owner_client.get(LIST).content.decode()


def test_owner_only_params_are_dropped_for_staff(
    owner, staff_client, owner_client, make_product, receive
):
    a, b = (make_product(n).variants.get() for n in ("Alfa", "Beta"))
    live(a, b)
    receive(owner, (a, 1, "9.00"), (b, 9, "1.00"))
    default = staff_client.get(LIST).content.decode()
    tricky = staff_client.get(LIST, {"sort": "-value", "show": "rate_up"}).content.decode()
    names = lambda h: re.findall(r"s-name\">([^<]+)<", h)  # noqa: E731
    assert names(tricky) == names(default) == ["Alfa", "Beta"]
    owner_sorted = owner_client.get(LIST, {"sort": "-value"}).content.decode()
    assert names(owner_sorted) == ["Alfa", "Beta"]  # 9.00 vs 9.00? tie by pk order


def test_category_filter(owner_client, make_product, variant, category):
    from apps.catalogue.models import Category

    other = Category.objects.create(slug="altro", name_it="Altro", name_en="Other")
    live(variant)
    html = owner_client.get(LIST, {"cat": other.pk}).content.decode()
    assert "Rosa" not in html
    html = owner_client.get(LIST, {"cat": category.pk}).content.decode()
    assert "Rosa" in html


# ---- V12 pager, preference, scroll window -------------------------------------------------------


def test_numbered_pager_and_scroll_window_markup(owner_client, make_product):
    made = [make_product(f"Item {i:02d}").variants.get() for i in range(25)]
    live(*made)
    html = owner_client.get(LIST).content.decode()
    assert "1\u201320 of 25" in html
    assert 'class="p-pages"' in html and 'rel="next"' in html
    assert "data-scroll-window" in html and 'data-items="#s-rows"' in html
    assert 'data-pages="2"' in html and 'data-keep="100"' in html
    # every row carries its dedupe key
    assert html.count("data-select-item") == 20
    page2 = owner_client.get(LIST, {"page": 2}).content.decode()
    assert "21\u201325 of 25" in page2
    assert owner_client.get(LIST, {"page": "junk"}).status_code == 200
    assert owner_client.get(LIST, {"page": 99}).status_code == 200


def test_per_page_preference_is_saved_and_applied(owner_client, make_product):
    made = [make_product(f"Item {i:02d}").variants.get() for i in range(25)]
    live(*made)
    response = owner_client.post(
        "/portal/stock/per-page/", {"key": "stock", "per_page": "30", "next": LIST}
    )
    assert response.status_code == 302 and response["Location"] == LIST
    html = owner_client.get(LIST).content.decode()
    assert "1\u201325 of 25" in html and 'class="p-pages"' not in html
    bad = owner_client.post("/portal/stock/per-page/", {"key": "stock", "per_page": "7"})
    assert bad.status_code == 400
    assert (
        owner_client.post("/portal/stock/per-page/", {"key": "x", "per_page": "20"}).status_code
        == 400
    )
    evil = owner_client.post(
        "/portal/stock/per-page/", {"key": "stock", "per_page": "20", "next": "https://evil.test/"}
    )
    assert evil["Location"] == LIST


# ---- card ---------------------------------------------------------------------------------------


def test_card_owner_sees_lots_with_cost_staff_none(
    owner, owner_client, staff_client, variant, receive
):
    receive(owner, (variant, 3, COST))
    mine = owner_client.get(card_url(variant)).content.decode()
    assert "€17.31" in mine and "incl. IVA" in mine and "Stock value at cost" in mine
    theirs = staff_client.get(card_url(variant)).content.decode()
    assert COST not in theirs and "€" not in theirs and "IVA" not in theirs
    assert "3 of 3 left" in theirs
    assert "Reorder level" in theirs


def test_card_siblings_chips_for_variants(owner_client, multi_variants):
    html = owner_client.get(card_url(multi_variants[0])).content.decode()
    assert html.count("p-chips s-chips") == 1
    assert f'href="/portal/stock/v/{multi_variants[1].pk}/"' in html


def test_card_movements_notes_owner_only(owner, owner_client, staff_client, variant, receive):
    receive(owner, (variant, 3, "5.00"))
    assert "Purchase" in staff_client.get(card_url(variant)).content.decode()
    page = owner_client.get(card_url(variant) + "movements/").content.decode()
    assert "+3" in page


def test_moves_page_pages(owner, owner_client, variant, receive):
    for _ in range(3):
        receive(owner, (variant, 1, "1.00"))
    assert owner_client.get(card_url(variant) + "movements/", {"page": 9}).status_code == 200


# ---- V7 / T10: staff pages hide cost, strict templates ------------------------------------------


@pytest.mark.usefixtures("strict_templates")
def test_staff_pages_have_no_invalid_and_no_cost(
    owner, staff_client, variant, multi_variants, supplier, receive
):
    live(variant, *multi_variants)
    receive(owner, (variant, 3, COST), (multi_variants[0], 2, COST), supplier_id=supplier.pk)
    for path in (
        LIST,
        card_url(variant),
        card_url(multi_variants[0]),
        card_url(variant) + "movements/",
        LIST + "?show=low&q=ros",
    ):
        html = staff_client.get(path).content.decode()
        assert "INVALID" not in html, path
        assert COST not in html, path
        assert "€" not in html, path


@pytest.mark.usefixtures("strict_templates")
def test_owner_pages_have_no_invalid(owner, owner_client, variant, supplier, receive):
    live(variant)
    receive(owner, (variant, 3, COST), supplier_id=supplier.pk)
    for path in (LIST, card_url(variant), card_url(variant) + "movements/"):
        assert "INVALID" not in owner_client.get(path).content.decode(), path


# ---- V9 CSP -------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_no_inline_script_style_or_hx_on(request, who, variant, owner, receive):
    receive(owner, (variant, 3, COST))
    client = request.getfixturevalue(who)
    for path in (LIST, card_url(variant)):
        html = client.get(path).content.decode()
        assert not INLINE_SCRIPT.search(html), path
        assert not STYLE_ATTR.search(html), path
        assert not HX_ON.search(html), path


# ---- V10 query caps -----------------------------------------------------------------------------


def _count(client, path, django_assert_max_num_queries, cap):
    with django_assert_max_num_queries(cap):
        assert client.get(path).status_code == 200


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_stock_list_queries_do_not_grow_with_rows(
    request, who, owner, make_product, receive, django_assert_max_num_queries
):
    client = request.getfixturevalue(who)
    first = make_product("Uno").variants.get()
    live(first)
    receive(owner, (first, 1, "1.00"))
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as small:
        client.get(LIST)
    many = [make_product(f"Item {i:02d}").variants.get() for i in range(15)]
    live(*many)
    receive(owner, *[(v, 1, "1.00") for v in many])
    with CaptureQueriesContext(connection) as big:
        client.get(LIST)
    assert len(big) == len(small)
    assert len(big) <= 14


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_card_and_moves_query_caps(
    request, who, owner, variant, receive, django_assert_max_num_queries
):
    client = request.getfixturevalue(who)
    for _ in range(4):
        receive(owner, (variant, 1, "1.00"))
    _count(client, card_url(variant), django_assert_max_num_queries, 16)
    _count(client, card_url(variant) + "movements/", django_assert_max_num_queries, 14)


# ---- V11 products table stock column ------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_products_table_has_stock_column(request, who, owner, make_product, receive):
    client = request.getfixturevalue(who)
    a = make_product("Alfa").variants.get()
    b = make_product("Beta").variants.get()
    c = make_product("Gamma").variants.get()
    receive(owner, (a, 7, "1.00"), (b, 2, "1.00"))
    Variant.objects.filter(pk=b.pk).update(low_stock_threshold=5)

    hold_stock(b, 2)
    html = client.get("/portal/products/").content.decode()
    assert "p-col-stock" in html and "Stock" in html
    assert re.search(r'p-col-stock"[^>]*>\s*<span class="p-num">7</span>', html)
    assert "Sold out" in html  # Beta: 2 on hand, 2 reserved
    assert 'class="p-none"' in html  # Gamma never stocked
    assert "p-hide-phone" not in re.search(r'<td class="p-col-stock[^"]*"', html).group(0)
    assert c.pk


def test_products_list_query_count_unchanged_by_the_column(
    owner_client, owner, make_product, receive, django_assert_max_num_queries
):
    for i in range(6):
        v = make_product(f"Item {i}").variants.get()
        receive(owner, (v, 1, "1.00"))
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as ctx:
        owner_client.get("/portal/products/")
    more = [make_product(f"More {i}").variants.get() for i in range(6)]
    receive(owner, *[(v, 1, "1.00") for v in more])
    with CaptureQueriesContext(connection) as ctx2:
        owner_client.get("/portal/products/")
    assert len(ctx2) == len(ctx)


# ---- V8 menu ------------------------------------------------------------------------------------


def test_menu_items_have_real_paths():
    items = {i.key: i for i in menu.all_items()}
    assert items["stock"].url == "/portal/stock/"
    assert items["purchases"].url == "/portal/purchases/"
    assert items["suppliers"].url == "/portal/suppliers/"
    assert items["new-purchase"].url == "/portal/purchases/new/"
    assert reverse("portal:stock_list") == "/portal/stock/"
    # Build B: the two owner screens have real paths too
    assert items["adjustments"].url == "/portal/adjustments/"
    assert items["damaged"].url == "/portal/damaged/"


def test_sidebar_links_and_bottom_bar_point_to_the_pages(staff_client):
    html = staff_client.get("/portal/").content.decode()
    assert 'href="/portal/stock/"' in html
    assert 'href="/portal/purchases/new/"' in html
    assert 'href="/portal/suppliers/"' in html


def test_adjustments_page_opens_for_owner(owner_client):
    assert owner_client.get("/portal/adjustments/").status_code == 200
