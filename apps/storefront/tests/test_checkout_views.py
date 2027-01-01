# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-005 Build B4: the checkout page, the quote partial and the placing POST over HTTP."""

import re
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import translation

from apps.core.models import RateBucket
from apps.orders.cart import checkout_keys
from apps.orders.cart import services as cart_services
from apps.orders.cart import session as cart_session
from apps.orders.cart.selectors import current_cart
from apps.orders.models import Cart, CartItem, Order
from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.orders.tests.svc import fingerprint_for, items_of, make_customer, stock_up
from apps.shop.models import CapKind, CapZone, ShippingMethod, ShopSettings

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]

INLINE_SCRIPT = re.compile(
    r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>", re.I
)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)
COST_SENTINEL = "13.37"


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses: look the same
    as a real request (autocommit) for the limiter only."""

    def __init__(self, conn):
        self._conn = conn

    in_atomic_block = False

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    # Pin the limiter's clock to the middle of a window: a test that crosses a window edge
    # would see its counter start again (windows align to the Unix epoch).
    pinned = datetime(2026, 12, 15, 10, 5, tzinfo=UTC)
    monkeypatch.setattr(ratelimit, "timezone", SimpleNamespace(now=lambda: pinned))
    cache.clear()
    RateBucket.objects.all().delete()
    with override_settings(STOREFRONT_CART_ENABLED=True, ORDERS_CHECKOUT_OPEN=True):
        yield


@pytest.fixture
def stocked(owner, make_product):
    item = make_product("Rosa").variants.get()
    stock_up(owner, item, 20, cost=COST_SENTINEL)
    return item


def u(name: str, *args: str, lang: str = "en") -> str:
    with translation.override(lang):
        return reverse(f"storefront:{name}", args=list(args))


def cart_for(client: Client, item, qty: int = 2, user=None) -> Cart:
    """A cart for the client's session (or the logged-in account) holding `qty` of `variant`."""
    if user is not None:
        client.force_login(user)
    else:
        session = client.session
        cart_session.cart_id(session, create=True)
        session.save()
    request = SimpleNamespace(
        user=user or SimpleNamespace(is_authenticated=False), session=client.session
    )
    cart = current_cart(request, create=True)
    assert cart is not None
    cart_services.add_item(cart, item.pk, qty)
    return cart


def key_for(client: Client, user=None) -> str:
    if user is not None:
        return checkout_keys.issue(checkout_keys.binding_for(user.pk, None))
    return checkout_keys.issue(
        checkout_keys.binding_for(None, cart_session.session_hash(client.session))
    )


def form_data(
    client: Client,
    item,
    qty: int = 2,
    *,
    option: str = "A",
    delivery: str = "standard",
    cap: str = "50100",
    user=None,
    **over: Any,
) -> dict[str, Any]:
    items = items_of((item, qty))
    data: dict[str, Any] = {
        "email": "buyer@example.test",
        "name": "Mario Rossi",
        "phone": "3331234567",
        "delivery_method": delivery,
        "recipient": "Maria",
        "street": "Via Roma 1",
        "cap": cap,
        "city": "Firenze",
        "province": "FI",
        "payment_option": option,
        "accept_terms": "on",
        "checkout_key": key_for(client, user),
        "quote_fingerprint": fingerprint_for(
            items, option=option, delivery=delivery, cap=cap, user=user
        ),
    }
    data.update(over)
    return data


def coverage(cap: str = "50100") -> None:
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap=cap)
    CapZone.objects.get_or_create(kind=CapKind.COD, cap=cap)


# --- gate, empty, page -------------------------------------------------------------------------
def test_closed_gate_shows_coming_soon_and_post_is_403(client, stocked):
    cart_for(client, stocked)
    with override_settings(ORDERS_CHECKOUT_OPEN=False, ORDERS_CHECKOUT_DEV_PREVIEW=False):
        page = client.get(u("checkout"))
        assert page.status_code == 200 and "Orders coming soon" in page.text
        assert client.post(u("checkout"), form_data(client, stocked)).status_code == 403
        assert client.post(u("checkout_quote"), {}).status_code == 403
    assert Order.objects.count() == 0


def test_empty_cart_shows_the_empty_page(client):
    r = client.get(u("checkout"))
    assert r.status_code == 200 and "Your cart is empty" in r.text


def test_page_is_clean_and_hardened(client, stocked):
    cart_for(client, stocked)
    r = client.get(u("checkout"))
    assert r.status_code == 200
    assert r["Cache-Control"] == "no-store" and r["Referrer-Policy"] == "same-origin"
    assert r["X-Robots-Tag"] == "noindex"
    assert not INLINE_SCRIPT.search(r.text) and not STYLE_ATTR.search(r.text)
    assert "hx-on" not in r.text and COST_SENTINEL not in r.text
    assert "Order with obligation to pay" in r.text and 'name="checkout_key"' in r.text


def test_consent_links_to_the_terms_page(client, stocked):
    cart_for(client, stocked)
    r = client.get(u("checkout"))
    assert f'<a href="{u("terms")}">' in r.text and 'href="#terms"' not in r.text
    assert u("terms") == "/en/terms-of-sale/" or u("terms").endswith("/")


def test_guest_sees_only_option_a_enabled(client, stocked):
    cart_for(client, stocked)
    r = client.get(u("checkout"))
    enabled = {o["code"]: o["enabled"] for o in r.context["options"]}
    assert enabled == {"A": True, "B": False, "C": False}
    assert "Log in to use this payment option." in r.text


def test_pickup_is_offered_and_hides_nothing_server_side_for_standard(client, stocked):
    cart_for(client, stocked)
    r = client.get(u("checkout"))
    assert (
        'id="co-address"' in r.text
        and 'co-address" aria-labelledby="h-address" hidden' not in r.text
    )
    assert 'value="pickup"' in r.text


# --- quote partial -----------------------------------------------------------------------------
def test_quote_returns_summary_options_and_oob_fingerprint(client, stocked):
    cart_for(client, stocked)
    r = client.post(u("checkout_quote"), {"delivery_method": "pickup", "payment_option": "B"})
    assert r.status_code == 200
    assert 'hx-swap-oob="true"' in r.text and 'name="quote_fingerprint"' in r.text
    assert 'id="co-options"' in r.text and "Total" in r.text
    assert r["Cache-Control"] == "no-store"
    assert COST_SENTINEL not in r.text


def test_quote_falls_back_to_a_for_a_denied_option(client, stocked):
    cart_for(client, stocked)
    r = client.post(u("checkout_quote"), {"delivery_method": "standard", "payment_option": "C"})
    assert r.status_code == 200 and r.context["option"] == "A"


def test_quote_with_a_shipping_error_does_not_say_free(client, stocked):
    coverage("50100")
    cart_for(client, stocked)
    r = client.post(
        u("checkout_quote"), {"delivery_method": "express", "cap": "20100", "payment_option": "A"}
    )
    assert r.status_code == 200 and r.context["quote"].shipping_error
    shipping = re.search(r"<dt>Shipping</dt><dd>(.*?)</dd>", r.text, re.S)
    assert shipping and shipping.group(1).strip() == "\u2014" and "Free" not in shipping.group(1)


def test_quote_trigger_is_not_the_form(client, stocked):
    """htmx validates a form before it posts; the trigger must be a plain element."""
    cart_for(client, stocked)
    page = client.get(u("checkout")).text
    form_tag = re.search(r'<form class="co"[^>]*>', page).group(0)
    assert "hx-post" not in form_tag
    assert re.search(r'<div id="co-quote"[^>]*hx-include="#co-form"', page)


def test_quote_rate_limit_is_60_per_10_minutes(client, stocked):
    cart_for(client, stocked)
    codes = [client.post(u("checkout_quote"), {}).status_code for _ in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429
    last = client.post(u("checkout_quote"), {})
    assert last["Retry-After"]


# --- T28 / T28b delivery and options -----------------------------------------------------------
def test_t28_express_cap_and_cutoff(client, stocked):
    from datetime import time

    coverage("50100")
    ShippingMethod.objects.filter(code="express").update(cutoff_time=time(0, 0, 1))
    user = make_customer(verified=True)
    cart_for(client, stocked, user=user)
    page = client.get(u("checkout"))
    assert "Order before 00:00 to ship the same day." in page.text
    r = client.post(
        u("checkout_quote"), {"delivery_method": "express", "cap": "50100", "payment_option": "C"}
    )
    assert r.context["option"] == "C" and "cut-off has passed" in r.text
    wrong = client.post(
        u("checkout_quote"), {"delivery_method": "express", "cap": "20100", "payment_option": "C"}
    )
    assert wrong.context["option"] == "A" and "not available for your postcode" in wrong.text


def test_t28b_pickup_allows_b_and_c_for_a_verified_customer(client, stocked):
    user = make_customer(verified=True)
    cart_for(client, stocked, user=user)
    r = client.post(u("checkout_quote"), {"delivery_method": "pickup", "payment_option": "A"})
    assert {o["code"]: o["enabled"] for o in r.context["options"]} == {
        "A": True,
        "B": True,
        "C": True,
    }
    r = client.post(
        u("checkout"), form_data(client, stocked, option="B", delivery="pickup", user=user)
    )
    assert r.status_code == 303


def test_t28b_standard_to_a_cod_express_cap_hides_b_and_c_with_a_reason(client, stocked):
    coverage("50100")
    user = make_customer(verified=True)
    cart_for(client, stocked, user=user)
    r = client.post(
        u("checkout_quote"), {"delivery_method": "standard", "cap": "50100", "payment_option": "A"}
    )
    by = {o["code"]: o for o in r.context["options"]}
    assert not by["B"]["enabled"] and not by["C"]["enabled"]
    assert (
        "only for Pickup or Express" in by["B"]["reason"] and "only for Pickup or Express" in r.text
    )


def test_pickup_hides_the_address_block_on_a_pickup_rerender(client, stocked):
    cart_for(client, stocked)
    r = client.post(u("checkout"), form_data(client, stocked, delivery="pickup", accept_terms=""))
    assert r.status_code == 422
    assert re.search(r'id="co-address"[^>]*\shidden', r.text)


# --- placing -----------------------------------------------------------------------------------
# plan-006: with PayPal configured the done page shows the buttons (apps/storefront/tests/
# test_paypal_pages.py); these plan-005 tests keep checking the page without PayPal keys.
PAYPAL_UNCONFIGURED = override_settings(
    PAYPAL_CLIENT="integrations.paypal.client.HttpPayPalClient",
    PAYPAL_CLIENT_ID="",
    PAYPAL_CLIENT_SECRET="",
)


@PAYPAL_UNCONFIGURED
def test_place_a_order_redirects_to_done_and_clears_the_cart(client, stocked):
    cart = cart_for(client, stocked)
    r = client.post(u("checkout"), form_data(client, stocked))
    order = Order.objects.get()
    assert r.status_code == 303 and r["Location"] == u("checkout_done", order.number)
    assert order.payment_option == "A" and order.status == "new"
    assert not CartItem.objects.filter(cart=cart).exists()
    done = client.get(r["Location"])
    assert done.status_code == 200 and "Payment is not available yet" in done.text


def test_t01_posted_prices_and_totals_are_ignored(client, stocked):
    cart_for(client, stocked)
    data = form_data(
        client, stocked, price="0.01", total="0.01", unit_price="0.01", subtotal="0.01"
    )
    r = client.post(u("checkout"), data)
    assert r.status_code == 303
    order = Order.objects.get()
    assert order.subtotal == Decimal("50.00") and order.total == Decimal("55.90")


def test_double_post_gives_one_order(client, stocked):
    cart_for(client, stocked)
    data = form_data(client, stocked)
    first = client.post(u("checkout"), data)
    second = client.post(u("checkout"), data)
    assert first.status_code == 303 and second.status_code == 303
    assert first["Location"] == second["Location"] and Order.objects.count() == 1


def test_validation_errors_give_422_with_field_markup(client, stocked):
    cart_for(client, stocked)
    r = client.post(
        u("checkout"), form_data(client, stocked, email="nope", street="", accept_terms="")
    )
    assert r.status_code == 422
    assert 'class="f err"' in r.text and "aria-invalid" in r.text and 'class="fmsg"' in r.text
    assert Order.objects.count() == 0 and "Order with obligation to pay" in r.text


def test_stale_fingerprint_gives_409_with_a_fresh_one(client, stocked):
    cart_for(client, stocked)
    r = client.post(u("checkout"), form_data(client, stocked, quote_fingerprint="stale"))
    assert r.status_code == 409 and "Prices or availability changed" in r.text
    assert Order.objects.count() == 0
    assert r.context["fingerprint"] != "stale"


def test_foreign_checkout_key_gives_409_and_a_new_key(client, stocked):
    cart_for(client, stocked)
    foreign = checkout_keys.issue("c:somebody-else")
    r = client.post(u("checkout"), form_data(client, stocked, checkout_key=foreign))
    assert r.status_code == 409 and r.context["checkout_key"] != foreign
    assert Order.objects.count() == 0


def test_unbuyable_line_gives_409_and_is_dropped(client, stocked):
    cart_for(client, stocked)
    data = form_data(client, stocked)
    type(stocked).objects.filter(pk=stocked.pk).update(active=False)
    r = client.post(u("checkout"), data)
    assert r.status_code in (409,) and Order.objects.count() == 0


# --- T10 forged options -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("option", "delivery", "verified"),
    [
        ("B", "pickup", False),
        ("C", "pickup", False),
        ("B", "standard", True),
        ("C", "standard", True),
    ],
)
def test_t10_forged_option_gives_400_and_nothing_is_created(
    client, stocked, option, delivery, verified
):
    coverage("50100")
    user = make_customer(verified=True) if verified else None
    cart_for(client, stocked, user=user)
    r = client.post(
        u("checkout"), form_data(client, stocked, option=option, delivery=delivery, user=user)
    )
    assert r.status_code == 400 and Order.objects.count() == 0


def test_t10_c_over_the_limit_and_non_cod_cap(client, stocked):
    ShopSettings.objects.filter(pk=1).update(pay_later_limit=Decimal("150.00"))
    user = make_customer(verified=True)
    cart_for(client, stocked, user=user, qty=7)  # 175.00 > 150
    r = client.post(
        u("checkout"), form_data(client, stocked, qty=7, option="C", delivery="pickup", user=user)
    )
    assert r.status_code == 400 and Order.objects.count() == 0
    client.cookies.clear()
    user2 = make_customer(verified=True)
    cart_for(client, stocked, user=user2)
    r = client.post(
        u("checkout"),
        form_data(client, stocked, option="C", delivery="express", cap="20100", user=user2),
    )
    assert r.status_code == 400 and Order.objects.count() == 0


# --- T09 limits --------------------------------------------------------------------------------
def _place_unpaid(client: Client, item, user=None, **extra: Any):
    cart_for(client, item, user=user)
    return client.post(u("checkout"), form_data(client, item, user=user), **extra)


def test_t09_fourth_open_order_per_session_is_429(client, stocked):
    codes = [
        _place_unpaid(client, stocked, REMOTE_ADDR=f"10.1.0.{i}").status_code for i in range(4)
    ]
    assert codes == [303, 303, 303, 429]
    assert Order.objects.count() == 3


def test_t09_fourth_open_order_per_account_is_429(stocked):
    user = make_customer()
    codes = []
    for i in range(4):
        c = Client()
        codes.append(_place_unpaid(c, stocked, user=user, REMOTE_ADDR=f"10.2.0.{i}").status_code)
    assert codes == [303, 303, 303, 429]


def test_t09_fourth_open_order_per_ip_is_429(stocked):
    codes = [_place_unpaid(Client(), stocked, REMOTE_ADDR="10.3.0.1").status_code for _ in range(4)]
    assert codes == [303, 303, 303, 429]


def test_t09_email_only_collision_does_not_block(stocked):
    for i in range(3):
        assert _place_unpaid(Client(), stocked, REMOTE_ADDR=f"10.4.0.{i}").status_code == 303
    c = Client()
    cart_for(c, stocked)
    r = c.post(u("checkout"), form_data(c, stocked), REMOTE_ADDR="10.4.9.9")
    assert r.status_code == 303  # same email, new session and new IP


def test_t09_rate_limit_5_per_session_and_10_per_ip(client, stocked):
    cart_for(client, stocked)
    bad = form_data(client, stocked, email="nope")
    codes = [client.post(u("checkout"), bad, REMOTE_ADDR="10.5.0.1").status_code for _ in range(6)]
    assert codes == [422] * 5 + [429]
    assert client.post(u("checkout"), bad, REMOTE_ADDR="10.5.0.1")["Retry-After"]
    codes = []
    for _ in range(11):
        c = Client()
        cart_for(c, stocked)
        codes.append(
            c.post(
                u("checkout"), form_data(c, stocked, email="nope"), REMOTE_ADDR="10.5.0.2"
            ).status_code
        )
    assert codes[:10] == [422] * 10 and codes[10] == 429


def test_a_429_post_without_a_cart_creates_no_cart_row(stocked):
    codes = []
    for _ in range(11):
        c = Client()
        r = c.post(u("checkout"), {"email": "nope"}, REMOTE_ADDR="10.8.0.1")
        codes.append(r.status_code)
    assert codes[:10] == [422] * 10 and codes[10] == 429
    assert Cart.objects.count() == 0


def test_a_refused_pickup_option_rerenders_with_no_cap(client, stocked):
    cart_for(client, stocked)
    r = client.post(
        u("checkout"), form_data(client, stocked, option="B", delivery="pickup", cap="50100")
    )
    assert r.status_code == 400
    assert r.context["delivery"] == "pickup" and r.context["cap"] == ""


@pytest.mark.parametrize(
    ("mutate", "text"),
    [
        (lambda fake, v: fake.plan.clear(), "The offer has ended, price updated."),
        (
            lambda fake, v: fake.plan.update({v: (11, 1, "20.00", "s1", "left")}),
            "The offer has changed, prices updated.",
        ),
    ],
)
def test_offer_ended_or_changed_gives_409_with_its_own_message(client, stocked, mutate, text):
    from apps.orders.pricing_providers import (
        isolated_registry,
        register_facts_loader,
        register_provider,
    )
    from apps.orders.tests.pricing_helpers import FakeOffer

    fake = FakeOffer({stocked.pk: (11, 2, "20.00", "s1", "left")})
    with isolated_registry():
        register_provider("offer", fake)
        register_facts_loader("offer", fake.loader, always=True)
        cart_for(client, stocked)
        data = form_data(client, stocked)  # the page showed the offer price
        mutate(fake, stocked.pk)
        r = client.post(u("checkout"), data)
    assert r.status_code == 409 and text in r.text
    assert Order.objects.count() == 0


def test_after_an_offer_409_the_fresh_fingerprint_places_the_order(client, stocked):
    from apps.orders.pricing_providers import (
        isolated_registry,
        register_facts_loader,
        register_provider,
    )
    from apps.orders.tests.pricing_helpers import FakeOffer

    fake = FakeOffer({stocked.pk: (11, 2, "20.00", "s1", "left")})
    with isolated_registry():
        register_provider("offer", fake)
        register_facts_loader("offer", fake.loader, always=True)
        cart_for(client, stocked)
        data = form_data(client, stocked)
        fake.plan.update({stocked.pk: (11, 1, "20.00", "s1", "left")})
        r = client.post(u("checkout"), data)
        assert r.status_code == 409 and Order.objects.count() == 0
        fresh = r.context["fingerprint"]
        assert fresh and fresh != data["quote_fingerprint"]
        again = client.post(
            u("checkout"),
            {**data, "quote_fingerprint": fresh, "checkout_key": r.context["checkout_key"]},
        )
    assert again.status_code == 303 and Order.objects.count() == 1


def test_delivery_prices_say_free_when_this_cart_ships_free(client, stocked):
    """The option cards and the summary must agree (customer check 2027-01-01)."""
    ShopSettings.objects.filter(pk=1).update(free_shipping_threshold=Decimal("1000.00"))
    cart_for(client, stocked)
    fees = {d["code"]: d["fee"] for d in client.get(u("checkout")).context["deliveries"]}
    assert fees["standard"] > 0
    ShopSettings.objects.filter(pk=1).update(free_shipping_threshold=Decimal("1.00"))
    fees = {d["code"]: d["fee"] for d in client.get(u("checkout")).context["deliveries"]}
    assert not any(fees.values())
    quote = client.post(u("checkout_quote"), {"delivery_method": "standard"}).text
    assert 'id="co-fee-standard" hx-swap-oob="true">Free<' in quote


def test_checkout_says_what_can_be_returned(client, stocked):
    cart_for(client, stocked)
    assert "days from delivery to change your mind" in client.get(u("checkout")).text
    type(stocked.product).objects.filter(pk=stocked.product_id).update(returnable=False)
    text = client.get(u("checkout")).text
    assert "Cannot be returned: " in text and "days from delivery to change" not in text


def test_a_sold_out_line_is_named_and_leads_back_to_the_cart(client, stocked):
    from apps.orders.tests.svc import place

    cart_for(client, stocked)
    data = form_data(client, stocked)
    for n in (1, 2):  # other shoppers take all 20 pieces
        place((stocked, 10), email=f"{n}@example.test", session=f"s{n}")
    r = client.post(u("checkout"), data)
    assert r.status_code == 409 and "is sold out. Remove it from your cart." in r.text
    assert "Only 0" not in r.text and "Back to the cart" in r.text
    cart = client.get(u("cart")).text
    assert "Sold out" in cart and "Only 0" not in cart
