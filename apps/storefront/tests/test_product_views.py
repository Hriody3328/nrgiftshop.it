"""plan-003 WP3: product view (F4, F5, F9, S1, Q2, D1-D4)."""

import re
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import translation

from apps.catalogue.models import Category, Product
from apps.shop.models import ShippingMethod, ShopSettings

from .test_product_selectors import V, build_product

pytestmark = pytest.mark.django_db


@pytest.fixture
def cat(db):
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


INLINE_SCRIPT = re.compile(
    r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>", re.I
)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)


def url(lang: str, slug: str) -> str:
    with translation.override(lang):
        return reverse("storefront:product", kwargs={"slug": slug})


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
        contents_it="Rose\nBiglietto",
        variants=[
            V("S", price="10.00", default=True, image=0),
            V("M", price="15.00", qty=0, image=1),
        ],
    )  # fmt: skip


def test_right_slug_renders_in_both_languages(client, rosa):
    it = client.get(url("it", "rosa"))
    assert it.status_code == 200
    html = it.content.decode()
    assert "Rosa rossa" in html and "Biglietto" in html
    en = client.get(url("en", "red-rose"))
    assert en.status_code == 200 and "Red rose" in en.content.decode()


def test_other_language_slug_redirects_301_to_canonical(client, rosa):
    r = client.get(url("it", "red-rose"))
    assert r.status_code == 301 and r["Location"] == "/it/prodotto/rosa/"
    r = client.get(url("en", "rosa"))
    assert r.status_code == 301 and r["Location"] == "/en/product/red-rose/"


def test_redirect_keeps_only_a_numeric_v(client, rosa):
    r = client.get(url("it", "red-rose"), {"v": "12", "next": "https://evil.example"})
    assert r["Location"] == "/it/prodotto/rosa/?v=12"
    assert client.get(url("it", "red-rose"), {"v": "1x"})["Location"] == "/it/prodotto/rosa/"


def test_unknown_inactive_and_hidden_category_are_404(client, cat, rosa):
    assert client.get(url("it", "nope")).status_code == 404
    other = build_product(cat, "spento")
    Product.objects.filter(pk=other.product.pk).update(active=False)
    assert client.get(url("it", "spento")).status_code == 404
    hidden_cat = Category.objects.create(slug="x", name_it="X", active=False)
    inside = build_product(hidden_cat, "dentro")
    assert client.get(url("it", "dentro")).status_code == 404 and inside
    no_price = build_product(cat, "senza", variants=[V(active=False)])
    assert client.get(url("it", "senza")).status_code == 404 and no_price


def test_post_is_not_allowed(client, rosa):
    assert client.post(url("it", "rosa")).status_code == 405


def test_v_param_is_validated(client, rosa):
    m = rosa.variants[("M", None)].pk
    s = rosa.variants[("S", None)].pk
    pick = lambda html: re.search(r'name="variant_id" value="(\d+)"', html).group(1)  # noqa: E731
    assert pick(client.get(url("it", "rosa"), {"v": m}).content.decode()) == str(m)
    for bad in ("999999", "abc", "-1", "9" * 30, ""):
        assert pick(client.get(url("it", "rosa"), {"v": bad}).content.decode()) == str(s)


def test_chips_are_links_and_sold_out_variant_is_greyed_not_disabled(client, rosa):
    html = client.get(url("it", "rosa")).content.decode()
    m = rosa.variants[("M", None)].pk
    assert f'href="?v={m}"' in html and "data-chip" in html
    assert "chip out" in html  # M is sold out
    html_m = client.get(url("it", "rosa"), {"v": m}).content.decode()
    assert re.search(r"<button[^>]*data-add-btn[^>]* disabled", html_m)


def test_cart_off_shows_disabled_fieldset_fields_and_contact_link(client, rosa, settings):
    settings.STOREFRONT_CART_ENABLED = False
    html = client.get(url("en", "red-rose")).content.decode()
    assert re.search(r'<fieldset class="pdp-fs" disabled>', html)
    for name in ("variant_id", "qty", "gift_note", "gift_wrap"):
        assert f'name="{name}"' in html
    assert 'maxlength="200"' in html and 'min="1" max="20"' in html
    assert 'href="/en/contact/?product=red-rose"' in html
    assert re.search(r"<button[^>]*data-add-btn[^>]* disabled", html)
    assert 'data-wish="' in html  # heart outside the disabled fieldset


def test_cart_on_enables_fieldset_and_hides_contact_link(client, cat, settings):
    settings.STOREFRONT_CART_ENABLED = True
    build_product(cat, "ok")
    html = client.get(url("it", "ok")).content.decode()
    assert "disabled" not in re.search(r'<fieldset class="pdp-fs"[^>]*>', html).group(0)
    assert "/contatti/?product=ok" not in html
    assert not re.search(r"<button[^>]*data-add-btn[^>]* disabled", html)


def test_hreflang_and_language_switch_use_per_language_slugs(client, rosa, settings):
    settings.SITE_URL = "https://shop.example"
    html = client.get(url("it", "rosa")).content.decode()
    assert (
        '<link rel="alternate" hreflang="it" href="https://shop.example/it/prodotto/rosa/">' in html
    )
    assert (
        '<link rel="alternate" hreflang="en" href="https://shop.example/en/product/red-rose/">'
        in html
    )
    assert 'name="next" value="/en/product/red-rose/"' in html
    assert 'name="next" value="/it/prodotto/rosa/"' in html


def test_setlang_from_a_product_ends_on_the_english_slug(client, rosa):
    # set_language rewrites the prefix only, keeping the IT slug, so the 301 must fix it
    r = client.post("/i18n/setlang/", {"language": "en", "next": "/it/prodotto/rosa/"})
    assert r["Location"] == "/en/product/rosa/"
    r2 = client.get(r["Location"])
    assert r2.status_code == 301 and r2["Location"] == "/en/product/red-rose/"
    assert client.get(r2["Location"]).status_code == 200
    # the switch form's own target (alternate path) is already canonical
    r3 = client.post("/i18n/setlang/", {"language": "en", "next": "/en/product/red-rose/"})
    assert r3["Location"] == "/en/product/red-rose/"


def test_shipping_accordion_shows_real_fees_and_threshold(client, rosa, shop_settings):
    ShippingMethod.objects.filter(code="standard").update(fee=Decimal("7.40"))
    ShopSettings.objects.filter(pk=1).update(free_shipping_threshold=Decimal("77.00"))
    html = client.get(url("en", "red-rose")).content.decode()
    assert "€7.40" in html and "€77.00" in html


def test_page_has_no_inline_script_style_and_no_sku(client, rosa):
    html = client.get(url("it", "rosa")).content.decode()
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)
    assert 'id="pdp-variants"' in html and "product.js" in html and "product.css" in html
    assert "SKU-" not in html and "hx-on" not in html
    assert "default-src 'self'" in client.get(url("it", "rosa"))["Content-Security-Policy"]


def test_variant_json_and_images_in_html(client, rosa):
    html = client.get(url("it", "rosa")).content.decode()
    assert 'data-start="0"' in html and html.count('class="pdp-slide"') == 2
    assert 'fetchpriority="high"' in html and html.count('loading="lazy"') >= 3
    assert "srcset=" in html and 'sizes="(min-width:960px) 50vw, 100vw"' in html


def test_page_without_images_options_or_contents(client, cat):
    build_product(cat, "nudo")
    html = client.get(url("it", "nudo")).content.decode()
    assert "pdp-ph" in html and "pdp-thumbs" not in html and 'class="pdp-opt"' not in html
    assert "pdp-contents" not in html


def test_all_sold_out_shows_ribbon_and_disabled_button(client, cat):
    build_product(cat, "finito", variants=[V(qty=0)])
    html = client.get(url("it", "finito")).content.decode()
    assert "pc-ribbon" in html and re.search(r"<button[^>]*data-add-btn[^>]* disabled", html)


def test_query_count_is_fixed(client, cat, django_assert_max_num_queries):
    for n in (3, 30):
        for i in range(n):
            build_product(
                cat, f"p{n}-{i}", options=(("S", "M"),), variants=[V("S"), V("M")], images=2
            )
    client.get(url("it", "p3-0"))  # warm content types / settings row
    # 7 find_public_product + 1 stock + 1 shipping + 1 related = 10, plus 3 for the shell
    # (settings, categories, occasions). Plan Q2 says 12: needs find_public_product to drop its
    # occasions / recipients prefetches (related reads the terms in SQL) -> 11.
    with django_assert_max_num_queries(
        17
    ):  # Q2 was 12; plan-010: offers, hidden ids, related variants; plan-009: page links
        assert client.get(url("it", "p30-0")).status_code == 200


def test_related_cards_render_with_language_links_and_sale(client, cat, rosa):
    build_product(
        cat, "ciclamino", slug_en="cyclamen", name_en="Cyclamen", images=1,
        variants=[V(price="8.00", compare="16.00")],
    )  # fmt: skip
    en = client.get(url("en", "red-rose")).content.decode()
    assert 'href="/en/product/cyclamen/"' in en and "-50%" in en and "Cyclamen" in en
    assert 'src="/media/p/ciclamino-0-t.jpg"' in en
