import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
from django.db import connection
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import translation

from apps.catalogue.selectors import ProductCard
from apps.storefront.context_processors import storefront

GOLDEN = json.loads((Path(__file__).parent / "card_portal_golden.json").read_text("utf-8"))


def _card(**over):
    base = {
        "product_id": 7,
        "slug": "s",
        "name": "Rosa",
        "category": "Fiori",
        "image_url": "/m/a.jpg",
        "thumb_url": "/m/t.jpg",
        "price_from": Decimal("12.50"),
        "price_varies": True,
        "compare_at": Decimal("15"),
        "sale_pct": 17,
        "badge": "sale",
        "active": True,
    }
    return ProductCard(**{**base, **over})


def _request(path: str):
    request = RequestFactory().get(path)
    # translated routes resolve only with their own language active (another test may leave "en" on)
    with translation.override(path.strip("/").split("/")[0]):
        request.resolver_match = resolve(path)
    return request


# H3: the portal Site view card must not change when the shop mode is added.
@pytest.mark.parametrize("lang", ["it", "en"])
def test_portal_card_markup_is_unchanged(lang):
    off = {"active": False, "price_from": None, "badge": "new", "image_url": "", "thumb_url": ""}
    with translation.override(lang):
        sale = render_to_string(
            "catalogue/partials/product_card.html", {"card": _card(), "mode": "portal"}
        )
        inactive = render_to_string(
            "catalogue/partials/product_card.html",
            {"card": _card(**off, compare_at=None, category=""), "mode": "portal"},
        )
    assert sale == GOLDEN[f"{lang}-sale"]
    assert inactive == GOLDEN[f"{lang}-off"]


def test_shop_card_has_stretched_link_heart_and_no_add_button():
    with translation.override("en"):
        html = render_to_string(
            "catalogue/partials/product_card.html",
            {"card": _card(), "mode": "shop", "slug": "red-rose", "sold_out": False},
        )
    assert 'class="pc-link" href="/en/product/red-rose/"' in html
    assert 'data-wish="7"' in html
    assert 'aria-pressed="false"' in html
    assert "pc-add" not in html
    assert "pc-ribbon" not in html
    assert "p-edit" not in html


def test_shop_card_sold_out_shows_ribbon():
    with translation.override("it"):
        html = render_to_string(
            "catalogue/partials/product_card.html",
            {"card": _card(), "mode": "shop", "slug": "rosa", "sold_out": True},
        )
    assert "pc-ribbon" in html
    assert "Esaurito" in html
    assert "pc-sold" in html


# H4: a page that never reads `sf` pays no queries.
@pytest.mark.django_db
def test_context_processor_is_lazy(django_assert_num_queries):
    with django_assert_num_queries(0):
        sf = storefront(RequestFactory().get("/it/"))["sf"]
        assert sf.cart_enabled is False
        assert sf.account_enabled is True  # test settings switch customer accounts on
    # plan-010 A8: the offers read is lazy too, ONE query, cached for the rest of the request
    with django_assert_num_queries(1):
        assert sf.offers_active is False and sf.active_offers == () and sf.first_offer is None
        assert sf.offers_link == "all"


@pytest.mark.django_db
def test_context_processor_reads_once_when_used(shop_settings, make_category, make_occasion):
    make_category("fiori", "Fiori", sort=1)
    make_occasion("compleanno", "Compleanno")
    sf = storefront(RequestFactory().get("/it/"))["sf"]
    with CaptureQueriesContext(connection) as ctx:
        _ = sf.shop, sf.shop, sf.categories, sf.categories, sf.occasions
    assert len(ctx) == 3


@pytest.mark.django_db
def test_portal_page_does_not_query_the_shell(client, make_user):
    make_user("owner@example.com", "owner")
    client.login(username="owner@example.com", password="pw-Str0ng!pass")
    with CaptureQueriesContext(connection) as ctx:
        client.get("/portal/")
    sql = " ".join(q["sql"] for q in ctx.captured_queries)
    assert "catalogue_occasion" not in sql
    # the sales per category on Home join the table; the shop's menu would read from it
    assert 'FROM "catalogue_category"' not in sql


@pytest.mark.django_db
def test_header_lists_active_categories_only_and_hides_future_icons(
    client, make_category, shop_settings
):
    make_category("fiori", "Fiori", name_en="Flowers", sort=1)
    make_category("vecchi", "Vecchi", sort=2, active=False)
    html = client.get("/en/").content.decode()
    assert 'href="/en/shop/?cat=fiori"' in html
    assert "Flowers" in html
    assert "cat=vecchi" not in html
    assert "Account" not in html
    assert 'aria-label="Cart"' not in html
    assert "Offers" not in html
    assert 'href="/en/wishlist/"' in html
    assert "data-wish-count" in html


@pytest.mark.django_db
def test_top_bar_uses_the_free_shipping_threshold(client, shop_settings):
    shop_settings.free_shipping_threshold = Decimal("75.00")
    shop_settings.save()
    assert "€75.00" in client.get("/en/").content.decode()
    shop_settings.free_shipping_threshold = None
    shop_settings.save()
    html = client.get("/en/").content.decode()
    assert "Free" not in html.split("</div>", 1)[0].split('class="topbar"')[1]
    assert "Gift wrapping always included" in html


# H5
@pytest.mark.django_db
def test_footer_shows_settings_and_hides_empty_fields(client, shop_settings, make_occasion):
    shop_settings.address_street = "Via dei Fiori 3"
    shop_settings.address_cap = "50123"
    shop_settings.address_city = "Firenze"
    shop_settings.phone = "+39 055 123456"
    shop_settings.vat_number = "12345678901"
    shop_settings.email = ""
    shop_settings.whatsapp = ""
    shop_settings.instagram_url = ""
    shop_settings.facebook_url = ""
    shop_settings.save()
    make_occasion("compleanno", "Compleanno", name_en="Birthday")
    html = client.get("/en/").content.decode()
    assert "Via dei Fiori 3" in html
    assert "50123 Firenze" in html
    assert 'href="tel:+39055123456"' in html
    assert "P.IVA 12345678901" in html
    assert 'href="/en/shop/?occ=compleanno"' in html
    assert "Birthday" in html
    assert "mailto:" not in html
    assert "wa.me" not in html
    assert "Instagram" not in html
    assert 'href="/en/privacy/"' in html


@pytest.mark.django_db
def test_footer_shows_social_and_whatsapp_when_set(client, shop_settings):
    shop_settings.whatsapp = "+39 055 1".replace(" ", "") + "2345678"
    shop_settings.instagram_url = "https://www.instagram.com/nrgift"
    shop_settings.save()
    html = client.get("/it/").content.decode()
    assert 'href="https://wa.me/39055' in html
    assert "https://www.instagram.com/nrgift" in html
    assert "facebook.com" not in html


@pytest.mark.django_db
def test_footer_quick_actions_map_link_and_language(client, shop_settings, settings):
    settings.STOREFRONT_CART_ENABLED = True
    shop_settings.address_street = "Via dell'Oca & Figli 3"
    shop_settings.address_city = "Firenze"
    shop_settings.phone = "+39 055 123456"
    shop_settings.whatsapp = "+390551234567"
    shop_settings.save()
    html = client.get("/it/").content.decode()
    footer = html[html.index('<footer class="footer">') :]
    actions = footer.split('<div class="f-acts">')[1].split("</div>")[0]
    assert re.findall(r'href="([^"]+)"', actions) == [
        "https://wa.me/390551234567",
        "tel:+39055123456",
        "/it/contatti/",
        "/it/ordine/nuovo-link/",
    ]
    assert "%2C%20Via%20dell%27Oca%20%26%20Figli%203%2C%20Firenze" in footer
    assert 'name="language"' not in footer  # the switch is in the header and the phone menu
    assert "Torna su" in footer


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("is_open", "ready", "shown"), [(True, True, True), (True, False, False), (False, True, False)]
)
def test_footer_names_paypal_only_when_it_can_take_money(
    client, shop_settings, monkeypatch, is_open, ready, shown
):
    monkeypatch.setattr("apps.orders.gate.checkout_open", lambda: is_open)
    monkeypatch.setattr("apps.storefront.context_processors.paypal_ready", lambda: ready)
    html = client.get("/en/").content.decode()
    assert ("Secure payment with PayPal" in html) is shown


@pytest.mark.django_db
def test_header_marks_the_current_page(client):
    html = client.get("/it/chi-siamo/").content.decode()
    assert 'href="/it/chi-siamo/" class="on" aria-current="page"' in html


@pytest.mark.django_db
def test_shell_loads_htmx_deferred_without_inline_hooks(client):
    html = client.get("/it/").content.decode()
    assert 'name="htmx-config"' in html
    assert '"allowEval":false' in html
    assert "vendor/htmx.min.js" in html
    assert "hx-on" not in html


@pytest.mark.django_db
def test_js_flag_is_set_in_head_before_first_paint(client):
    # html.js must be on before the first paint, or the phone filter sheet flips after it (CLS).
    html = client.get("/it/negozio/").content.decode()
    head = html.split("</head>")[0]
    tag = re.search(r"<script[^>]*storefront/js/js-flag\.js[^>]*>", head)
    assert tag, "js-flag.js must be loaded in <head>"
    assert "defer" not in tag.group(0) and "async" not in tag.group(0)


@pytest.mark.django_db
def test_search_box_is_a_plain_form_to_the_shop(client):
    html = client.get("/it/").content.decode()
    assert 'action="/it/negozio/"' in html
    assert 'hx-get="/it/cerca/suggerimenti/"' in html
    assert 'name="q"' in html


# hreflang / language switch with alternate_paths
def test_hreflang_honours_alternate_paths(settings):
    settings.SITE_URL = "https://shop.example"
    request = _request("/it/negozio/")
    out = Template("{% load storefront_tags %}{% hreflang_links as a %}{{ a|safe }}").render(
        Context(
            {
                "request": request,
                "alternate_paths": {"it": "/it/prodotto/rosa/", "en": "/en/product/rose/"},
            }
        )
    )
    assert "('it', 'https://shop.example/it/prodotto/rosa/')" in out
    assert "('en', 'https://shop.example/en/product/rose/')" in out


@pytest.mark.django_db
def test_language_switch_posts_the_other_language_path():
    request = _request("/it/negozio/")
    with translation.override("it"):
        html = render_to_string(
            "storefront/partials/language_switch.html",
            {"request": request, "alternate_paths": {"it": "/it/a/", "en": "/en/b/"}},
        )
    assert 'name="next" value="/en/b/"' in html
    assert 'name="next" value="/it/a/"' in html


@pytest.mark.django_db
def test_language_switch_without_alternates_keeps_the_page():
    request = _request("/it/negozio/")
    html = render_to_string("storefront/partials/language_switch.html", {"request": request})
    assert html.count('name="next" value="/it/negozio/"') == 2


# template tags
def test_qs_with_keeps_sets_and_removes_params():
    request = RequestFactory().get("/it/negozio/?cat=a&cat=b&sort=new&page=2")
    tpl = Template("{% load storefront_tags %}{% qs_with page=3 sort=None more=1 %}")
    out = tpl.render(Context({"request": request}))
    assert out == "?cat=a&amp;cat=b&amp;page=3&amp;more=1"


def test_qs_with_lists_and_empty():
    request = RequestFactory().get("/it/negozio/")
    out = Template("{% load storefront_tags %}{% qs_with cat=cats %}").render(
        Context({"request": request, "cats": ["x", "y"]})
    )
    assert out == "?cat=x&amp;cat=y"
    assert (
        Template("{% load storefront_tags %}{% qs_with page=None %}").render(
            Context({"request": request})
        )
        == "?"
    )


def test_wish_button_is_accessible_and_escaped():
    with translation.override("en"):
        out = Template('{% load storefront_tags %}{% wish_button 5 "x\\"y" %}').render(Context())
    assert 'data-wish="5"' in out
    assert 'aria-pressed="false"' in out
    assert 'aria-label="Add to wishlist"' in out
    assert 'class="pc-fav x&quot;y"' in out


# the routes exist and answer (WP2-WP5 replace the stubs)
@pytest.mark.django_db
@pytest.mark.parametrize("lang", ["it", "en"])
@pytest.mark.parametrize(
    "name", ["home", "shop", "about", "contact", "wishlist", "privacy", "search_suggest"]
)
def test_stub_routes_answer_200(client, lang, name):
    from django.urls import reverse

    with translation.override(lang):
        url = reverse(f"storefront:{name}")
    assert client.get(url).status_code == 200


@pytest.mark.django_db
def test_home_new_redirects_without_htmx_and_renders_with_it(client):
    from django.urls import reverse

    with translation.override("it"):
        url = reverse("storefront:home_new")
    assert client.get(url).status_code == 302
    assert client.get(url, headers={"HX-Request": "true"}).status_code == 200
