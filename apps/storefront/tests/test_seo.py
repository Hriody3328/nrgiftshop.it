"""Sitemap, canonical addresses, link previews and structured data (plan-015, 2026-12-31)."""

import json
import re
import xml.etree.ElementTree as ET

import pytest
from django.contrib.staticfiles import finders
from django.template import Context, Template, TemplateSyntaxError

from apps.catalogue.models import Category, Product
from apps.content.tests.page_helpers import version_row

from .test_content_pages import custom_page, get, live
from .test_product_selectors import V, build_product

pytestmark = pytest.mark.django_db

SITE = "https://shop.example"
NS = {
    "s": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "x": "http://www.w3.org/1999/xhtml",
}


@pytest.fixture(autouse=True)
def _site(settings):
    settings.SITE_URL = SITE


@pytest.fixture
def cat(shop_settings):
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


@pytest.fixture
def rosa(cat):
    return build_product(
        cat,
        "rosa",
        slug_en="red-rose",
        name_it="Rosa rossa",
        name_en="Red rose",
        options=(("S", "M"),),
        images=2,
        variants=[
            V("S", price="10.00", default=True, image=0),
            V("M", price="15.00", qty=0, image=1),
        ],
    ).product


def head(html: str, prop: str) -> str:
    found = re.search(rf'<meta (?:property|name)="{prop}" content="([^"]*)">', html)
    assert found, prop
    return found[1]


def canonical(html: str) -> list[str]:
    return re.findall(r'<link rel="canonical" href="([^"]*)">', html)


def ld(html: str) -> list[dict]:
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    return [json.loads(block) for block in blocks]


def locs(client) -> dict[str, ET.Element]:
    res = client.get("/sitemap.xml")
    assert res.status_code == 200
    assert res["Content-Type"] == "application/xml; charset=utf-8"
    root = ET.fromstring(res.content)  # noqa: S314 (our own answer)
    return {url.findtext("s:loc", namespaces=NS): url for url in root.findall("s:url", NS)}


# --- sitemap ----------------------------------------------------------------------------------
def test_sitemap_lists_a_product_in_both_languages_with_alternates(client, rosa):
    found = locs(client)
    it, en = f"{SITE}/it/prodotto/rosa/", f"{SITE}/en/product/red-rose/"
    for url in (it, en):
        links = {
            link.get("hreflang"): link.get("href") for link in found[url].findall("x:link", NS)
        }
        assert links == {"it": it, "en": en, "x-default": it}
        assert re.fullmatch(r"\d{4}-\d\d-\d\d", found[url].findtext("s:lastmod", namespaces=NS))


def test_sitemap_has_the_fixed_pages_and_only_filled_categories(client, rosa):
    Category.objects.create(slug="vuota", name_it="Vuota")
    found = locs(client)
    for path in ("/it/", "/en/", "/it/negozio/", "/en/about/", "/it/contatti/", "/it/privacy/"):
        assert SITE + path in found
    assert f"{SITE}/it/negozio/?cat=fiori" in found
    assert not any("vuota" in url for url in found)


def test_sitemap_leaves_out_hidden_products_and_private_pages(client, rosa):
    Product.objects.filter(pk=rosa.pk).update(active=False)
    found = locs(client)
    assert not any("rosa" in url for url in found)
    for part in ("carrello", "cassa", "account", "portal", "preferiti", "ordine"):
        assert not any(part in url for url in found), part


def test_sitemap_lists_content_pages_only_when_live(client, shop_settings):
    assert f"{SITE}/it/cookie/" not in locs(client)
    live("cookie")
    version_row(custom_page("news", in_footer=True))
    version_row(custom_page("hidden"))
    found = locs(client)
    assert f"{SITE}/en/cookie-policy/" in found
    assert f"{SITE}/it/pagine/news/" in found
    assert not any("hidden" in url for url in found)


def test_every_sitemap_address_answers(client, rosa):
    live("faq", faq=[{"q_it": "Domanda?", "a_it": "<p>Risposta</p>"}])
    for url in locs(client):
        path = url.removeprefix(SITE)
        html = get(client, path)
        assert canonical(html) == [url], path


def test_sitemap_query_count_does_not_grow(client, cat, django_assert_num_queries):
    from apps.storefront.selectors.sitemap import sitemap_pages

    for i in range(4):
        build_product(cat, f"p{i}", slug_en=f"p{i}-en", variants=[V(price="5.00")])
    with django_assert_num_queries(4):
        sitemap_pages()


def test_robots_txt_names_the_sitemap(client):
    assert f"\nSitemap: {SITE}/sitemap.xml\n" in client.get("/robots.txt").content.decode()


# --- canonical --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/it/?utm_source=news", "/it/"),
        ("/it/negozio/?sort=price_asc&page=2", "/it/negozio/"),
        ("/it/negozio/?cat=fiori", "/it/negozio/?cat=fiori"),
        ("/en/shop/?occ=natale", "/en/shop/?occ=natale"),
        ("/it/negozio/?cat=fiori&new=1", "/it/negozio/"),
        ("/it/negozio/?cat=fiori&cat=casa", "/it/negozio/"),
        ("/it/negozio/?cat=%22%3E%3Cb%3E", "/it/negozio/"),
        ("/it/negozio/?cat=", "/it/negozio/"),
        ("/it/prodotto/rosa/?v=1", "/it/prodotto/rosa/"),
    ],
)
def test_canonical_address(client, rosa, path, expected):
    assert canonical(get(client, path)) == [SITE + expected]


@pytest.mark.parametrize("path", ["/it/carrello/", "/it/preferiti/"])
def test_private_pages_have_no_canonical_and_no_preview(client, shop_settings, settings, path):
    settings.STOREFRONT_CART_ENABLED = True
    html = get(client, path)
    assert canonical(html) == [] and "og:" not in html


@pytest.mark.parametrize("path", ["/it/non-esiste/", "/it/prodotto/manca/", "/it/pagine/manca/"])
def test_404_page_has_no_address_for_search_engines(client, shop_settings, path):
    res = client.get(path)
    html = res.content.decode()
    assert res.status_code == 404
    assert canonical(html) == [] and "og:" not in html and "hreflang" not in html


def test_language_links_are_the_canonical_addresses(client, rosa):
    html = get(client, "/it/negozio/?sort=price_asc&page=2")
    assert f'hreflang="it" href="{SITE}/it/negozio/"' in html
    assert f'hreflang="en" href="{SITE}/en/shop/"' in html
    html = get(client, "/it/negozio/?cat=fiori")
    assert f'hreflang="en" href="{SITE}/en/shop/?cat=fiori"' in html


# --- link previews ----------------------------------------------------------------------------
def test_product_preview_has_its_name_and_picture(client, rosa):
    html = get(client, "/en/product/red-rose/?v=9")
    assert head(html, "og:title") == "Red rose · NR Gift Shop Firenze"
    assert head(html, "og:url") == f"{SITE}/en/product/red-rose/"
    assert head(html, "og:locale") == "en_GB"
    image = head(html, "og:image")
    assert image.startswith(f"{SITE}/") and rosa.images.first().image.name in image


def test_page_without_a_picture_shows_the_logo(client, shop_settings):
    html = get(client, "/it/")
    assert "/static/storefront/img/logo" in head(html, "og:image")
    assert head(html, "og:description") == head(html, "description")
    assert finders.find("storefront/img/logo.jpg")


def test_quotes_in_a_name_cannot_leave_the_attribute(client, cat):
    build_product(cat, "q", slug_en="q-en", name_it='A "x"><b>&', variants=[V(price="5.00")])
    html = get(client, "/it/prodotto/q/")
    assert "<title>A &quot;x&quot;&gt;&lt;b&gt;&amp; · NR Gift Shop Firenze</title>" in html
    assert head(html, "og:title").startswith("A &quot;x&quot;&gt;&lt;b&gt;&amp; ·")


def test_capture_tag_needs_a_name():
    with pytest.raises(TemplateSyntaxError):
        Template("{% load storefront_tags %}{% capture %}x{% endcapture %}")
    text = Template('{% load storefront_tags %}{% capture as t %} a\n "b" {% endcapture %}{{ t }}')
    assert text.render(Context()) == "a &quot;b&quot;"


# --- structured data --------------------------------------------------------------------------
def test_product_data_has_the_price_range(client, rosa):
    product, crumbs = ld(get(client, "/it/prodotto/rosa/"))
    assert product["@type"] == "Product" and product["name"] == "Rosa rossa"
    assert len(product["image"]) == 2 and all(i.startswith(SITE) for i in product["image"])
    offer = product["offers"]
    assert (offer["@type"], offer["lowPrice"], offer["highPrice"], offer["priceCurrency"]) == (
        "AggregateOffer", "10.00", "15.00", "EUR",
    )  # fmt: skip
    assert [c["position"] for c in crumbs["itemListElement"]] == [1, 2, 3]
    assert crumbs["itemListElement"][1]["item"] == f"{SITE}/it/negozio/?cat=fiori"


@pytest.mark.parametrize(
    ("cart", "checkout", "qty", "expected"),
    [
        (True, True, 5, "InStock"),
        (True, False, 5, "InStoreOnly"),
        (False, False, 5, "InStoreOnly"),
        (True, True, 0, "OutOfStock"),
    ],
)
def test_availability_follows_stock_and_the_open_checkout(
    client, cat, settings, cart, checkout, qty, expected
):
    settings.STOREFRONT_CART_ENABLED = cart
    settings.ORDERS_CHECKOUT_OPEN = checkout
    build_product(cat, "uno", slug_en="one", variants=[V(price="12.50", qty=qty)])
    offer = ld(get(client, "/it/prodotto/uno/"))[0]["offers"]
    assert (offer["@type"], offer["price"]) == ("Offer", "12.50")
    assert offer["availability"] == f"https://schema.org/{expected}"


def test_product_text_cannot_close_the_script(client, cat):
    build_product(
        cat, "x", slug_en="x-en", name_it="</script><script>alert(1)</script>",
        variants=[V(price="5.00")],
    )  # fmt: skip
    html = get(client, "/it/prodotto/x/")
    assert "<script>alert" not in html
    assert ld(html)[0]["name"] == "</script><script>alert(1)</script>"


def test_home_tells_only_what_the_owner_filled_in(client, shop_settings):
    (shop,) = ld(get(client, "/it/"))
    assert shop["@type"] == "Store"
    assert not {"address", "telephone", "vatID", "sameAs"} & shop.keys()
    shop_settings.address_street = "Via Roma 1"
    shop_settings.address_cap = "50123"
    shop_settings.address_city = "Firenze"
    shop_settings.phone = "+39 055 000000"
    shop_settings.save()
    (shop,) = ld(get(client, "/it/"))
    assert shop["address"]["addressLocality"] == "Firenze"
    assert shop["telephone"] == "+39 055 000000"


# --- icons and the removed cookie box ---------------------------------------------------------
def test_favicon_answers_at_the_root(client):
    res = client.get("/favicon.ico")
    assert res.status_code == 302 and "storefront/img/favicon" in res["Location"]
    for name in ("favicon.ico", "apple-touch-icon.png"):
        assert finders.find(f"storefront/img/{name}")


def test_no_cookie_box_and_no_word_about_analytics(client, shop_settings):
    """Technical cookies only (D0014): nothing to consent to, so nothing is asked."""
    html = get(client, "/it/")
    assert 'id="cookie"' not in html and "analisi" not in html
