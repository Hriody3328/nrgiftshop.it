# ruff: noqa: F401, F811  (fixtures imported from the orders and checkout tests)
"""plan-011 C3: the shopper's discount code over HTTP (cart drawer, cart page, checkout, tracking,
receipt, emails). CT03, CT04 (storefront side), CT11, K15 / D5, D3, D15, R1, R10."""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import signing
from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.utils import timezone

from apps.marketing.models import Coupon
from apps.orders import emails
from apps.orders.fingerprint import SALT as FINGERPRINT_SALT
from apps.orders.models import Order
from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.orders.tests.svc import make_customer, place
from apps.shop.models import ShopSettings
from apps.storefront.tests.coupon_helpers import expire, fingerprint_of, make_coupon, pause
from apps.storefront.tests.test_checkout_views import (
    INLINE_SCRIPT,
    STYLE_ATTR,
    _env,
    cart_for,
    form_data,
    key_for,
    stocked,
    u,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
HTMX = {"HTTP_HX_REQUEST": "true"}
D = Decimal
DISCOUNT = "-€5.00"  # 10 % of 2 x 25.00


def apply(client: Client, code: str, *, htmx: bool = True, **extra):
    return client.post(u("cart_coupon"), {"code": code, **extra}, **(HTMX if htmx else {}))


def stored(client: Client) -> str | None:
    return client.session.get("coupon_code")


@pytest.fixture
def cart(client, stocked):
    return cart_for(client, stocked, 2)


# --- apply in the drawer and on the page ---------------------------------------------------------
def test_apply_in_the_drawer_shows_the_coupon_line(client, cart):
    make_coupon("NATALE10")
    r = apply(client, " natale10 ")
    assert r.status_code == 200
    html = r.text
    assert 'data-coupon-state="applied"' in html and "NATALE10" in html and DISCOUNT in html
    assert "You save" in html and "€5.00" in html
    assert r["Cache-Control"] == "no-store" and "cart:count" in r["HX-Trigger"]
    assert stored(client) == "NATALE10"
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


def test_no_js_apply_redirects_and_the_page_shows_it(client, cart):
    make_coupon("NATALE10")
    r = apply(client, "natale10", htmx=False)
    assert r.status_code == 303 and r["Location"] == u("cart")
    page = client.get(u("cart")).text
    assert (DISCOUNT in page and "NATALE10" in page and "<details" in page) or "coupon-chip" in page
    assert "coupon-chip" in page
    assert not INLINE_SCRIPT.search(page) and not STYLE_ATTR.search(page)


def test_remove_clears_the_code(client, cart):
    make_coupon("NATALE10")
    apply(client, "NATALE10")
    r = client.post(u("cart_coupon_remove"), **HTMX)
    assert r.status_code == 200 and DISCOUNT not in r.text and stored(client) is None
    apply(client, "NATALE10")
    r = client.post(u("cart_coupon_remove"))
    assert r.status_code == 303 and r["Location"] == u("cart") and stored(client) is None


def test_the_discount_is_counted_in_you_save_and_the_free_shipping_bar(client, cart):
    ShopSettings.objects.filter(pk=1).update(free_shipping_threshold=D("52.00"))
    make_coupon("NATALE10")
    plain = client.get(u("cart")).text
    assert "Add €2.00 more for free shipping." in plain
    apply(client, "NATALE10")
    page = client.get(u("cart")).text
    assert "Add €7.00 more for free shipping." in page  # 50.00 - 5.00 = 45.00 -> 7.00 short
    assert re.search(r'value="45\.00"', page)


# --- hard / soft errors, bad formats, limits (CT11) ----------------------------------------------
def test_a_hard_error_clears_the_code_and_a_soft_one_keeps_it(client, cart):
    make_coupon("OLD", ends_at=timezone.now() + timedelta(days=1))
    expire("OLD")
    r = apply(client, "old")
    assert "This code has expired." in r.text and 'role="alert"' in r.text
    assert stored(client) is None
    assert apply(client, "NOPE123").text.count("This code is not valid.") == 1
    assert stored(client) is None
    make_coupon("BIG", min_subtotal=D("100.00"))
    r = apply(client, "big")
    assert "Add €50.00 more to use this code." in r.text
    assert stored(client) == "BIG"
    assert "Add €50.00 more" in client.get(u("cart")).text  # still shown, still kept
    assert stored(client) == "BIG"


def test_a_bad_format_is_refused_and_never_stored(client, cart):
    r = apply(client, "!!")
    assert r.status_code == 200 and "This code is not valid." in r.text
    assert stored(client) is None
    r = apply(client, "A" * 90, htmx=False)
    assert r.status_code == 422 and "This code is not valid." in r.text
    assert stored(client) is None


def test_the_eleventh_apply_is_limited(client, cart):
    make_coupon("NATALE10")
    for _ in range(10):
        assert "Too many attempts" not in apply(client, "natale10").text
    r = apply(client, "natale10")
    assert (
        r.status_code == 200 and "Too many attempts. Please try again in a few minutes." in r.text
    )
    no_js = apply(client, "natale10", htmx=False)
    assert no_js.status_code == 429 and int(no_js["Retry-After"]) >= 1
    assert "Too many attempts" in no_js.text


def test_the_twenty_first_apply_from_one_ip_is_limited(client, cart):
    make_coupon("NATALE10")
    for _ in range(20):  # twenty other sessions, one IP: their own buckets stay low
        apply(Client(), "natale10")
    assert "Too many attempts" in apply(client, "natale10").text


def test_posted_price_and_discount_fields_are_ignored(client, cart):
    make_coupon("NATALE10")
    r = apply(client, "NATALE10", discount="99", price="0.01", coupon_discount="50", total="1")
    page = re.sub(r'(csrfmiddlewaretoken" value=|X-CSRFToken"?: ?)"[^"]*"', "", r.text)
    page = re.sub(
        r"(/media/|\?v=)\S*", "", page
    )  # random tokens and file names may hold any digits
    assert DISCOUNT in page and "99" not in page and "0.01" not in page


def test_the_cart_is_404_when_it_is_off_and_csrf_is_enforced(client, cart, settings):
    settings.STOREFRONT_CART_ENABLED = False
    assert apply(client, "x").status_code == 404
    assert client.post(u("cart_coupon_remove")).status_code == 404
    settings.STOREFRONT_CART_ENABLED = True
    strict = Client(enforce_csrf_checks=True)
    assert strict.post(u("cart_coupon"), {"code": "x"}).status_code == 403
    assert strict.post(u("checkout_coupon"), {"code": "x"}).status_code == 403
    assert client.get(u("cart_coupon")).status_code == 405


# --- checkout: D3 markup, htmx apply / remove, CT03 ----------------------------------------------
def test_the_coupon_form_sits_outside_the_checkout_form(client, cart):
    html = client.get(u("checkout")).text
    form_at = html.index('id="co-form"')
    open_at = html.index('id="co-coupon"')
    assert open_at < form_at
    assert "<form" not in html[open_at : html.index("</form>", open_at)]  # empty, never nested
    assert html.index("</form>", open_at) < form_at
    assert re.search(
        r'<input[^>]*name="code"[^>]*form="co-coupon"|<input[^>]*form="co-coupon"[^>]*name="code"',
        html,
    )
    assert html.count('action="/en/checkout/"') == 1  # only #co-form posts the order
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


def payload(token: str) -> object:
    """The signed content: two tokens of one quote differ in their timestamp."""
    return signing.loads(token, salt=FINGERPRINT_SALT)


def test_checkout_apply_and_remove_refresh_the_summary_and_fingerprint(client, cart):
    make_coupon("NATALE10")
    before = fingerprint_of(client.get(u("checkout")).text)
    posted = {
        "code": "natale10",
        "delivery_method": "standard",
        "cap": "50100",
        "payment_option": "A",
    }
    r = client.post(u("checkout_coupon"), posted, **HTMX)
    assert r.status_code == 200 and DISCOUNT in r.text and "NATALE10" in r.text
    after = fingerprint_of(r.text)
    assert payload(after) != payload(before) and 'hx-swap-oob="true"' in r.text
    assert r["Cache-Control"] == "no-store" and r["Referrer-Policy"] == "same-origin"
    gone = client.post(u("checkout_coupon_remove"), posted, **HTMX)
    assert gone.status_code == 200 and DISCOUNT not in gone.text
    assert payload(fingerprint_of(gone.text)) == payload(before) and stored(client) is None


def test_checkout_apply_without_js_goes_back_to_the_page(client, cart):
    make_coupon("NATALE10")
    r = client.post(u("checkout_coupon"), {"code": "natale10"})
    assert r.status_code == 303 and r["Location"] == u("checkout")
    assert DISCOUNT in client.get(u("checkout")).text
    gone = client.post(u("checkout_coupon_remove"))
    assert gone.status_code == 303 and stored(client) is None


def test_checkout_limit_bad_format_and_closed_gate(client, cart):
    for _ in range(10):
        client.post(u("checkout_coupon"), {"code": "nope123"}, **HTMX)
    r = client.post(u("checkout_coupon"), {"code": "nope123"}, **HTMX)
    assert r.status_code == 200 and "Too many attempts" in r.text
    no_js = client.post(u("checkout_coupon"), {"code": "nope123"})
    assert no_js.status_code == 429 and "Retry-After" in no_js
    with override_settings(ORDERS_CHECKOUT_OPEN=False, ORDERS_CHECKOUT_DEV_PREVIEW=False):
        assert client.post(u("checkout_coupon"), {"code": "x"}, **HTMX).status_code == 403
        assert client.post(u("checkout_coupon_remove")).status_code == 403


def test_checkout_bad_format(client, cart):
    r = client.post(u("checkout_coupon"), {"code": "!!"}, **HTMX)
    assert r.status_code == 200 and "This code is not valid." in r.text and stored(client) is None
    r = client.post(u("checkout_coupon"), {"code": "!!"})
    assert r.status_code == 422 and "This code is not valid." in r.text


def test_drawer_page_checkout_and_order_agree(client, stocked):
    """CT03: the same cart and code give the same discount everywhere, and on the order."""
    make_coupon("NATALE10")
    cart_for(client, stocked, 2)
    drawer = apply(client, "NATALE10")
    page = client.get(u("cart"))
    co = client.get(u("checkout"))
    for html in (drawer.text, page.text, co.text):
        assert DISCOUNT in html
    r = client.post(
        u("checkout"), form_data(client, stocked, 2, quote_fingerprint=fingerprint_of(co.text))
    )
    assert r.status_code == 303, r.text
    order = Order.objects.get()
    assert (order.coupon_code, order.coupon_discount) == ("NATALE10", D("5.00"))
    assert order.total == D("50.00") - D("5.00") + order.shipping_fee
    assert stored(client) is None  # used by this order (D5)


def test_the_coupon_comes_from_the_session_never_from_the_form(client, stocked):
    make_coupon("NATALE10")
    cart_for(client, stocked, 2)
    data = form_data(
        client, stocked, 2, coupon_code="NATALE10", coupon_discount="5.00", discount="9"
    )
    r = client.post(u("checkout"), data)
    assert r.status_code == 303
    order = Order.objects.get()
    assert (order.coupon_code, order.coupon_discount) == ("", D("0.00"))


# --- placement refusals (CT04 storefront side, K15, D5, R1) ---------------------------------------
def test_a_guest_stays_pending_until_placement_then_gets_409(client, stocked):
    make_coupon("NATALE10")
    place((stocked, 1), coupon_code="NATALE10", email="used@example.test")
    cart_for(client, stocked, 2)
    drawer = apply(client, "NATALE10")
    assert 'data-coupon-state="applied"' in drawer.text and "Checked at checkout." in drawer.text
    co = client.get(u("checkout"))
    assert "Checked at checkout." in co.text and DISCOUNT in co.text  # no email oracle (R1)
    data = form_data(
        client, stocked, 2, email="used@example.test", quote_fingerprint=fingerprint_of(co.text)
    )
    r = client.post(u("checkout"), data)
    assert r.status_code == 409 and "You have already used this code." in r.text
    assert Order.objects.count() == 1
    assert stored(client) is None  # hard error: the dead code leaves the session
    again = client.get(u("checkout"))
    assert DISCOUNT not in again.text and fingerprint_of(again.text)


def test_a_coupon_paused_after_the_page_loaded_gives_409(client, stocked):
    make_coupon("NATALE10")
    cart_for(client, stocked, 2)
    apply(client, "NATALE10")
    co = client.get(u("checkout"))
    pause("NATALE10")
    data = form_data(client, stocked, 2, quote_fingerprint=fingerprint_of(co.text))
    r = client.post(u("checkout"), data)
    assert r.status_code == 409 and "This code is not valid." in r.text
    assert not Order.objects.exists() and stored(client) is None


def test_a_soft_refusal_keeps_the_code(client, stocked):
    make_coupon("NATALE10", min_subtotal=D("40.00"))
    cart_for(client, stocked, 2)
    apply(client, "NATALE10")
    co = client.get(u("checkout"))
    Coupon.objects.filter(code="NATALE10").update(
        min_subtotal=D("500.00"), updated_at=timezone.now()
    )
    r = client.post(
        u("checkout"), form_data(client, stocked, 2, quote_fingerprint=fingerprint_of(co.text))
    )
    assert r.status_code == 409 and "Add a little more" in r.text
    assert not Order.objects.exists() and stored(client) == "NATALE10"


# --- free shipping, tracking, receipt, emails (D10, D15) ------------------------------------------
def test_a_free_shipping_coupon_shows_the_code_and_free_shipping(client, stocked):
    make_coupon("SPEDGRATIS", kind="free_shipping")
    cart_for(client, stocked, 1)
    r = apply(client, "SPEDGRATIS")
    assert "Free shipping" in r.text and "SPEDGRATIS" in r.text
    co = client.get(u("checkout"))
    assert "SPEDGRATIS" in co.text and "Free shipping" in co.text
    order = place((stocked, 1), coupon_code="SPEDGRATIS", email="free@example.test")
    assert (order.order.coupon_code, order.order.coupon_discount) == ("SPEDGRATIS", D("0.00"))
    track = client.get(u("order", order.order.number) + f"?t={order.raw_token}", follow=True).text
    assert "Coupon SPEDGRATIS" in track and "Free shipping" in track


def test_tracking_and_receipt_show_the_coupon_line(client, stocked):
    make_coupon("NATALE10")
    mine = make_customer()
    placed = place((stocked, 2), user=mine, coupon_code="NATALE10")
    track = client.get(u("order", placed.order.number) + f"?t={placed.raw_token}", follow=True).text
    assert "Coupon NATALE10" in track and DISCOUNT in track and "Subtotal" in track
    client.force_login(mine)
    receipt = client.get(u("order_receipt", placed.order.number)).text
    assert "Coupon NATALE10" in receipt and DISCOUNT in receipt


@pytest.mark.parametrize("template", ["order_placed", "order_confirmed", "order_new_alert"])
@pytest.mark.parametrize("lang", ["it", "en"])
def test_emails_carry_the_coupon_line(stocked, template, lang):
    make_coupon("NATALE10")
    make_coupon("SPEDGRATIS", kind="free_shipping")
    order = place((stocked, 2), coupon_code="NATALE10").order
    free = place((stocked, 1), coupon_code="SPEDGRATIS", email="f@example.test").order
    for name in ("email.html", "email.txt"):
        ctx = {**emails._base_context(order), "LANGUAGE_CODE": lang, "items": 2, "option": "A"}
        text = render_to_string(f"notify/{template}/{name}", ctx)
        assert "NATALE10" in text and "-€5.00" in text
        ctx = {**emails._base_context(free), "LANGUAGE_CODE": lang, "items": 1, "option": "A"}
        text = render_to_string(f"notify/{template}/{name}", ctx)
        free_text = "gratuita" if lang == "it" or template == "order_new_alert" else "free shipping"
        assert "SPEDGRATIS" in text and free_text in text
