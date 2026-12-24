# ruff: noqa: F401, F811
"""plan-003 WP2: live search suggestions (F3, Q2: at most 4 queries)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.storefront.tests.test_shop_selectors import (
    cats,
    make_live,
    owner,
)

pytestmark = pytest.mark.django_db

HX = {"HX-Request": "true"}


def _suggest(client, q, lang="it"):
    base = "/it/cerca/suggerimenti/" if lang == "it" else "/en/search/suggest/"
    return client.get(base, {"q": q}, headers=HX)


def test_under_two_characters_is_empty(client, make_live):
    make_live("Candela")
    for q in ("", "c", " c ", "%"):
        response = _suggest(client, q)
        assert response.status_code == 200 and response.content == b""
    assert "HX-Request" in _suggest(client, "c")["Vary"]


def test_top_five_rows_with_link_price_and_see_all(client, make_live):
    for i in range(8):
        make_live(f"Candela {i}")
    html = _suggest(client, "cand").content.decode()
    assert html.count('role="option"') == 6  # 5 products + "see all"
    assert 'href="/it/prodotto/candela-0/"' in html
    assert "€10.00" in html
    assert 'href="/it/negozio/?q=cand"' in html


def test_names_that_start_with_the_text_come_first(client, make_live):
    make_live("Una candela")
    make_live("Candela alta")
    html = _suggest(client, "candela").content.decode()
    assert html.index("Candela alta") < html.index("Una candela")


def test_no_match(client, make_live):
    make_live("Rosa")
    html = _suggest(client, "zzzz").content.decode()
    assert 'class="none"' in html and 'role="option"' not in html


def test_hidden_products_and_html_escaping(client, make_live):
    make_live("Candela nascosta", active=False)
    make_live("Candela <b>x</b>")
    html = _suggest(client, "candela").content.decode()
    assert "nascosta" not in html and "<b>x</b>" not in html and "&lt;b&gt;x" in html
    assert "<script" not in _suggest(client, "<script>alert(1)</script>").content.decode()


def test_english_uses_english_names_and_urls(client, make_live):
    p = make_live("Candela")
    from apps.catalogue.models import Product

    Product.objects.filter(pk=p.pk).update(name_en="Candle", slug_en="candle")
    html = _suggest(client, "cand", lang="en").content.decode()
    assert "Candle" in html and 'href="/en/product/candle/"' in html


def test_sold_out_is_shown_in_the_row(client, make_live):
    make_live("Candela", qty=0)
    assert (
        "Esaurito" in _suggest(client, "cand").content.decode()
        or "Sold out" in _suggest(client, "cand").content.decode()
    )


def test_query_count_is_fixed(client, make_live):
    for i in range(3):
        make_live(f"Candela {i}")
    with CaptureQueriesContext(connection) as small:
        _suggest(client, "cand")
    for i in range(20):
        make_live(f"Candela x{i}")
    with CaptureQueriesContext(connection) as big:
        _suggest(client, "cand")
    # 4 before plan-010; + the hidden-by-offer ids and one offer_prices call (A9)
    assert len(small) == len(big) <= 6
