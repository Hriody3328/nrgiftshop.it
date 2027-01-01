"""plan-005 B3: cart views over HTTP (T01 cart half, T29b, 409 / 422 / 429, gate, header, CSP)."""

import json
import re

import pytest
from django.core.cache import cache
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from apps.catalogue.models import Category, Variant
from apps.core.models import RateBucket
from apps.orders.cart.selectors import cart_count
from apps.orders.models import Cart, CartItem
from apps.storefront import context_processors
from apps.storefront.views import cart as cart_views

from .test_product_selectors import V, build_product

pytestmark = pytest.mark.django_db

INLINE_SCRIPT = re.compile(
    r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>", re.I
)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)
HTMX = {"HTTP_HX_REQUEST": "true"}


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses."""

    def __init__(self, conn):
        self._conn = conn

    in_atomic_block = False

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _env(monkeypatch, settings):
    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    cache.clear()
    RateBucket.objects.all().delete()
    settings.STOREFRONT_CART_ENABLED = True
    settings.ORDERS_CHECKOUT_OPEN = False
    settings.ORDERS_CHECKOUT_DEV_PREVIEW = False


@pytest.fixture
def cat(db):
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


@pytest.fixture
def rosa(cat):
    return build_product(cat, "rosa", name_it="Rosa", variants=[V(price="10.00", qty=5)])


@pytest.fixture
def sold(cat):
    return build_product(cat, "esaurito", name_it="Esaurito", variants=[V(qty=0)])


def vid(built) -> int:
    return next(iter(built.variants.values())).pk


def u(name: str, lang: str = "it", **kwargs) -> str:
    with translation.override(lang):
        return reverse(f"storefront:{name}", kwargs=kwargs or None)


def add(client, variant_id, qty=1, **extra):
    return client.post(u("cart_add"), {"variant_id": variant_id, "qty": qty, **extra})


def jpost(client, body, path=None):
    return client.post(
        path or u("cart_add"), data=json.dumps(body), content_type="application/json"
    )


# --- T01 cart half: the request never sets a price ------------------------------------------


def test_form_price_fields_are_ignored(client, rosa):
    r = add(client, vid(rosa), 2, price="0.01", unit_price="0.01", total="0.02")
    assert r.status_code == 303 and r["Location"] == u("cart")
    html = client.get(u("cart")).content.decode()
    assert "€20.00" in html or "€ 20.00" in html or "20.00" in html
    assert "0.01" not in html


@pytest.mark.parametrize("extra", [{"price": "0.01"}, {"total": 1}, {"unit_price": 1}, {"cost": 1}])
def test_json_with_any_other_key_is_400(client, rosa, extra):
    r = jpost(client, {"variant_id": vid(rosa), "qty": 1, **extra})
    assert r.status_code == 400
    assert not CartItem.objects.exists()


def test_json_bad_bodies_are_400(client, rosa):
    assert (
        client.post(u("cart_add"), data="[1]", content_type="application/json").status_code == 400
    )
    assert client.post(u("cart_add"), data="{", content_type="application/json").status_code == 400


def test_json_add_ok(client, rosa):
    r = jpost(client, {"variant_id": vid(rosa), "qty": 2, "gift_note": "Ciao", "gift_wrap": True})
    assert r.status_code == 200 and r.json()["count"] == 2
    item = CartItem.objects.get()
    assert (item.qty, item.gift_note, item.gift_wrap) == (2, "Ciao", True)


# --- HTMX / no-JS shapes ---------------------------------------------------------------------


def test_htmx_add_returns_drawer_and_trigger(client, rosa):
    r = client.post(u("cart_add"), {"variant_id": vid(rosa), "qty": 1}, **HTMX)
    assert r.status_code == 200
    assert json.loads(r["HX-Trigger"]) == {"cart:count": 1}
    html = r.content.decode()
    assert 'id="drawer-title"' in html and "<html" not in html and "Rosa" in html
    assert "HX-Request" in r["Vary"] and r["Cache-Control"] == "no-store"
    # the URL of the page must not change for a drawer request
    assert not any(h in r for h in ("HX-Push-Url", "HX-Replace-Url", "HX-Location", "HX-Redirect"))


def test_get_cart_partial_vs_page(client, rosa):
    add(client, vid(rosa))
    assert "<html" not in client.get(u("cart"), **HTMX).content.decode()
    page = client.get(u("cart"))
    assert page.status_code == 200 and "<html" in page.content.decode()
    assert "HX-Trigger" not in page


def test_empty_cart_has_shop_link(client):
    html = client.get(u("cart", "en")).content.decode()  # new msgids have no Italian yet (po-b3)
    assert "Go to the shop" in html and u("shop", "en") in html


def test_update_and_remove(client, rosa):
    add(client, vid(rosa))
    r = client.post(u("cart_update", variant_id=vid(rosa)), {"qty": 3}, **HTMX)
    assert r.status_code == 200 and json.loads(r["HX-Trigger"]) == {"cart:count": 3}
    assert CartItem.objects.get().qty == 3
    r = client.post(u("cart_update", variant_id=vid(rosa)), {"qty": 2, "gift_note": "Auguri"})
    assert r.status_code == 303
    item = CartItem.objects.get()
    assert (item.qty, item.gift_note, item.gift_wrap) == (2, "Auguri", False)
    r = client.post(u("cart_remove", variant_id=vid(rosa)), **HTMX)
    assert r.status_code == 200 and json.loads(r["HX-Trigger"]) == {"cart:count": 0}
    assert not CartItem.objects.exists()


# --- T29b over HTTP --------------------------------------------------------------------------


def test_update_remove_of_a_variant_not_in_my_cart_is_404(client, rosa, cat):
    other = build_product(cat, "tulipano", name_it="Tulipano", variants=[V()])
    add(client, vid(rosa))
    assert client.post(u("cart_update", variant_id=vid(other)), {"qty": 1}).status_code == 404
    assert client.post(u("cart_remove", variant_id=vid(other))).status_code == 404
    assert CartItem.objects.get().variant_id == vid(rosa)


def test_another_sessions_line_is_404_and_untouched(client, rosa):
    add(client, vid(rosa), 2)
    stranger = Client()
    assert stranger.post(u("cart_update", variant_id=vid(rosa)), {"qty": 1}).status_code == 404
    assert stranger.post(u("cart_remove", variant_id=vid(rosa))).status_code == 404
    add(stranger, vid(rosa), 1)  # own cart now exists, still not the other's line
    assert stranger.post(u("cart_update", variant_id=vid(rosa)), {"qty": 5}).status_code == 303
    assert sorted(CartItem.objects.values_list("qty", flat=True)) == [2, 5]


# --- 409 / 422 -------------------------------------------------------------------------------


def test_sold_out_is_409_with_notice(client, sold):
    r = add(client, vid(sold))
    assert r.status_code == 409 and "Esaurito" in r.content.decode()
    assert not CartItem.objects.exists()
    r = client.post(u("cart_add"), {"variant_id": vid(sold)}, **HTMX)
    assert r.status_code == 200 and "Esaurito" in r.content.decode()  # htmx swaps 2xx
    assert jpost(client, {"variant_id": vid(sold), "qty": 1}).status_code == 409


def test_cap_is_409_with_disponibili_solo(client, rosa):
    r = add(client, vid(rosa), 9)
    assert r.status_code == 409 and "Disponibili solo 5" in r.content.decode()
    assert CartItem.objects.get().qty == 5
    r = client.post(u("cart_add"), {"variant_id": vid(rosa), "qty": 1}, **HTMX)
    assert r.status_code == 200 and "Disponibili solo 5" in r.content.decode()
    body = jpost(client, {"variant_id": vid(rosa), "qty": 3}).json()
    assert body["available"] == 5 and "Disponibili solo 5" in body["error"]


@pytest.mark.parametrize("qty", ["0", "-1", "abc", "100"])
def test_bad_qty_is_422(client, rosa, qty):
    assert add(client, vid(rosa), qty).status_code == 422
    assert not CartItem.objects.exists()


def test_unknown_variant_is_409_not_a_crash(client, rosa):
    assert add(client, 999_999).status_code == 409


def test_unbuyable_line_is_dropped_with_notice(client, rosa):
    add(client, vid(rosa))
    Variant.objects.filter(pk=vid(rosa)).update(active=False)
    html = client.get(u("cart")).content.decode()
    assert "non è più disponibile" in html and not CartItem.objects.exists()


# --- gate, header, checkout link -------------------------------------------------------------


def test_gate_off_is_404_and_no_header_icon(client, rosa, settings):
    settings.STOREFRONT_CART_ENABLED = False
    assert client.get(u("cart")).status_code == 404
    assert add(client, vid(rosa)).status_code == 404
    assert client.post(u("cart_update", variant_id=vid(rosa)), {"qty": 1}).status_code == 404
    assert client.post(u("cart_remove", variant_id=vid(rosa))).status_code == 404
    html = client.get(u("home")).content.decode()
    assert "cart-link" not in html and 'id="drawer"' not in html and "cart.js" not in html


def test_header_has_cart_link_and_count(client, rosa):
    html = client.get(u("shop")).content.decode()
    assert 'aria-controls="drawer"' in html and f'href="{u("cart")}"' in html
    assert re.search(r'<span class="n" data-cart-count', html)
    add(client, vid(rosa), 3)
    html = client.get(u("shop")).content.decode()
    assert re.search(r'<span class="n has" data-cart-count aria-hidden="true">3</span>', html)


def test_cart_count_makes_no_query_for_a_visitor_without_a_cart(client):
    request = RequestFactory().get("/")
    from django.contrib.auth.models import AnonymousUser
    from django.contrib.sessions.backends.signed_cookies import SessionStore

    request.user = AnonymousUser()
    request.session = SessionStore()
    from django.db import connection

    with CaptureQueriesContext(connection) as ctx:
        assert cart_count(request) == 0
        assert context_processors.storefront(request)["sf"].cart_count == 0
    assert len(ctx) == 0
    assert not Cart.objects.exists()


def test_checkout_link_only_when_open(client, rosa, settings):
    add(client, vid(rosa))
    html = client.get(u("cart", "en")).content.decode()
    assert "Orders coming soon" in html and u("checkout", "en") not in html
    settings.ORDERS_CHECKOUT_OPEN = True
    html = client.get(u("cart", "en")).content.decode()
    assert f'href="{u("checkout", "en")}"' in html and "Orders coming soon" not in html


def test_cost_never_shown(client, rosa):
    add(client, vid(rosa))
    html = client.get(u("cart")).content.decode().lower()
    assert "unit_cost" not in html and "cost" not in html.replace("costo", "")


# --- product card Add button -----------------------------------------------------------------


def test_card_add_button_only_for_a_single_buyable_variant(client, cat, settings):
    one = build_product(cat, "uno", name_it="Uno", variants=[V()])
    build_product(cat, "due", name_it="Due", options=(("S", "M"),), variants=[V("S"), V("M")])
    build_product(cat, "zero", name_it="Zero", variants=[V(qty=0)])
    html = client.get(u("shop")).content.decode()
    forms = re.findall(r'<div class="pc-addform">.*?</div>', html, re.S)
    adds = [f for f in forms if "hx-post" in f]
    assert len(adds) == 1 and f'"variant_id": "{vid(one)}"' in adds[0]
    picks = [f for f in forms if "pc-pick" in f]  # more than one size: a link to choose
    assert len(picks) == 1 and "/it/prodotto/due/" in picks[0]
    assert "csrfmiddlewaretoken" in adds[0]
    assert "<form" not in adds[0]  # the shop grid sits inside the GET filter form: no nesting
    settings.STOREFRONT_CART_ENABLED = False
    assert "pc-addform" not in client.get(u("shop")).content.decode()


# --- CSP -------------------------------------------------------------------------------------


def test_no_inline_script_or_style_attribute(client, rosa):
    add(client, vid(rosa), 2, gift_note="Ciao")
    pages = [
        client.get(u("cart")).content.decode(),
        client.get(u("cart"), **HTMX).content.decode(),
        client.get(u("shop")).content.decode(),
        client.get(u("product", slug="rosa")).content.decode(),
    ]
    for html in pages:
        assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)
        assert "hx-on" not in html
    product = pages[3]
    assert 'hx-post="' + u("cart_add") + '"' in product and f'action="{u("cart_add")}"' in product
    for name in ("variant_id", "qty", "gift_note", "gift_wrap"):
        assert f'name="{name}"' in product
    assert "csrfmiddlewaretoken" in product


# --- rate limit ------------------------------------------------------------------------------


def test_rate_limit_429_with_retry_after(client, rosa, monkeypatch):
    from apps.core import ratelimit

    monkeypatch.setattr(
        cart_views,
        "_scopes",
        lambda ip, ses: [
            ratelimit.Scope("cart:ip", ip, 2, 600),
            ratelimit.Scope("cart:ses", ses, 2, 600),
        ],
    )
    assert add(client, vid(rosa)).status_code == 303
    assert add(client, vid(rosa)).status_code == 303
    r = add(client, vid(rosa))
    assert r.status_code == 429 and int(r["Retry-After"]) >= 1
    r = client.post(u("cart_add"), {"variant_id": vid(rosa)}, **HTMX)
    assert r.status_code == 429 and "HX-Trigger" not in r
    assert jpost(client, {"variant_id": vid(rosa)}).status_code == 429
    assert CartItem.objects.get().qty == 2


def test_rate_limit_scopes_are_the_documented_ones():
    scopes = {s.scope: (s.limit, s.window_seconds) for s in cart_views._scopes("ip", "ses")}
    assert scopes == {"cart:ip": (120, 600), "cart:ses": (60, 600)}


def test_get_only_and_post_only(client, rosa):
    assert client.post(u("cart")).status_code == 405
    assert client.get(u("cart_add")).status_code == 405


def test_line_limit_cap_is_not_reported_as_stock(client, rosa):
    from apps.shop.models import ShopSettings

    ShopSettings.objects.filter(pk=1).update(max_line_qty=3)
    body = jpost(client, {"variant_id": vid(rosa), "qty": 4}).json()
    assert body["available"] == 3 and "Disponibili solo" not in body["error"]
    assert "3" in body["error"]
    html = client.get(u("cart")).content.decode()
    assert "Disponibili solo" not in html  # the line shows the per-item limit, not the stock
