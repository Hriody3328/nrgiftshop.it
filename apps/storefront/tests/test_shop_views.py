# ruff: noqa: F401, F811
"""plan-003 WP2: the shop view (full page, htmx fragments, history restore, query counts)."""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.storefront.tests.test_shop_selectors import (
    cats,
    make_live,
    occs,
    owner,
    pers,
)

pytestmark = pytest.mark.django_db

HX = {"HX-Request": "true"}
HX_BACK = {"HX-Request": "true", "HX-History-Restore-Request": "true"}


@pytest.fixture
def shop_url():
    return "/it/negozio/"


def test_full_page_it_and_en(client, make_live):
    make_live("Rosa rossa", qty=3)
    html = client.get("/it/negozio/").content.decode()
    assert "<!DOCTYPE html>" in html and 'id="shop-filters"' in html
    assert "Rosa rossa" in html and "1 prodotto" in html
    assert 'hx-get="/it/negozio/"' in html and 'hx-replace-url="true"' in html
    en = client.get("/en/shop/")
    assert en.status_code == 200 and 'hx-get="/en/shop/"' in en.content.decode()


def test_works_without_js_apply_button_and_plain_link(client, make_live):
    for i in range(35):
        make_live(f"P{i:02d}", qty=1)
    html = client.get("/it/negozio/?cat=fiori&sort=price").content.decode()
    assert '<form class="shop" id="shop-filters" method="get"' in html
    assert 'type="submit"' in html and 'id="show-btn"' in html and 'class="lbl-apply"' in html
    link = re.search(r'<a class="btn btn-line" data-more href="([^"]+)"', html)
    assert link and "page=2" in link.group(1) and "more=" not in link.group(1)
    assert "cat=fiori" in link.group(1)
    assert "checked" in html


def test_htmx_returns_fragment_with_oob_and_vary(client, make_live, occs):
    make_live("Rosa", occasions=[occs["natale"]])
    response = client.get("/it/negozio/?occ=natale", headers=HX)
    html = response.content.decode()
    assert "<html" not in html and 'id="shop-grid"' in html
    for oob in ("fc-cat-fiori", "fc-occ-natale", "fc-occ-nozze", "fc-price-0-25", "fc-new"):
        assert f'id="{oob}"' in html
    assert html.count('hx-swap-oob="true"') >= 8
    for oob_id in ("filter-badge", "clear-link", "show-label"):
        assert f'id="{oob_id}"' in html and f'id="{oob_id}"' in html
    assert 'name="occ"' not in html  # the inputs are never re-rendered (focus stays)
    vary = response["Vary"]
    assert "HX-Request" in vary and "HX-History-Restore-Request" in vary
    assert "HX-Request" in client.get("/it/negozio/")["Vary"]


def test_zero_counts_are_marked(client, make_live, occs):
    make_live("Rosa", occasions=[occs["natale"]])
    html = client.get("/it/negozio/?occ=natale", headers=HX).content.decode()
    assert re.search(r'id="fc-occ-nozze" hx-swap-oob="true" data-zero>0<', html)
    assert re.search(r'id="fc-occ-natale" hx-swap-oob="true">1<', html)


# V7
def test_history_restore_returns_the_full_page(client, make_live):
    make_live("Rosa")
    html = client.get("/it/negozio/?cat=fiori", headers=HX_BACK).content.decode()
    assert "<!DOCTYPE html>" in html and 'id="shop-filters"' in html
    assert "hx-swap-oob" not in html


# F-shop4
def test_show_more_fragment_and_full_page_n(client, make_live):
    for i in range(65):
        make_live(f"P{i:02d}", qty=1)
    full = client.get("/it/negozio/?page=3&sort=price").content.decode()
    assert full.count('class="pc ') + full.count('class="pc"') == 65 or full.count("<article") == 65
    more = client.get("/it/negozio/?page=2&more=1&sort=price", headers=HX).content.decode()
    assert more.count("<article") == 30 and "data-more" in more and "page=3" in more
    assert 'id="shop-count"' not in more and "hx-swap-oob" not in more
    last = client.get("/it/negozio/?page=3&more=1&sort=price", headers=HX).content.decode()
    assert last.count("<article") == 5 and "data-more" not in last
    # `more` without HTMX is just a full page
    assert "<!DOCTYPE html>" in client.get("/it/negozio/?page=2&more=1").content.decode()


# F-shop3
@pytest.mark.parametrize(
    "qs",
    [
        "price=x",
        "page=999",
        "page=-3",
        "cat=%3Cscript%3E",
        "sort=zzz",
        "min=abc&max=9e99",
        "q=%00%0d%0a",
        "cat=" + ",".join(f"c{i}" for i in range(60)),
        "new=%FF",
    ],
)
def test_bad_params_never_error(client, make_live, qs):
    make_live("Rosa")
    assert client.get(f"/it/negozio/?{qs}").status_code == 200
    assert client.get(f"/it/negozio/?{qs}", headers=HX).status_code == 200


def test_script_in_q_is_escaped(client, make_live):
    make_live("Rosa")
    html = client.get("/it/negozio/?q=%3Cscript%3Ealert(1)%3C/script%3E").content.decode()
    assert "<script>alert(1)" not in html


def test_no_results_state(client, make_live):
    make_live("Rosa")
    html = client.get("/it/negozio/?q=zzzzzz").content.decode()
    assert 'class="noresults"' in html and 'id="shop-grid"' not in html


def test_inactive_products_never_shown(client, make_live):
    make_live("Visible")
    make_live("Hidden", active=False)
    html = client.get("/it/negozio/").content.decode()
    assert "Visible" in html and "Hidden" not in html


def test_sold_out_card_is_marked(client, make_live):
    make_live("Finito", qty=0)
    assert "pc-ribbon" in client.get("/it/negozio/").content.decode()


# V1: Q2 budgets, independent of the product count
def _queries(client, url, **kw):
    with CaptureQueriesContext(connection) as ctx:
        assert client.get(url, **kw).status_code == 200
    return len(ctx)


def test_query_counts_are_fixed(client, make_live, occs):
    for i in range(5):
        make_live(f"A{i}", occasions=[occs["natale"]])
    full5 = _queries(client, "/it/negozio/?occ=natale&sort=price")
    hx5 = _queries(client, "/it/negozio/?occ=natale", headers=HX)
    for i in range(35):
        make_live(f"B{i}", occasions=[occs["nozze"]])
    assert _queries(client, "/it/negozio/?occ=natale&sort=price") == full5
    assert _queries(client, "/it/negozio/?occ=natale", headers=HX) == hx5
    # plan-010 A9: 14 / 11 before offers; + active offers, hidden ids, one offer_prices call
    # plan-009: + the page links of the shell
    assert full5 <= 17 and hx5 <= 14
    # "Show more": 5 before plan-010; + hidden ids and one offer_prices call
    assert _queries(client, "/it/negozio/?page=2&more=1", headers=HX) <= 6
    print("queries", full5, hx5)
