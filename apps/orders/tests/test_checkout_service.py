"""submit_checkout: one transaction for the order and the emptied cart; replay; key binding."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser

from apps.orders.cart import checkout_keys, selectors, services
from apps.orders.errors import CheckoutKeyUsed, PriceChanged
from apps.orders.models import CartItem, Order
from apps.orders.pricing import QuoteItem
from apps.orders.services import checkout
from apps.orders.services.placement import Address, Contact, PlaceOrderInput
from apps.orders.tests.svc import fingerprint_for, make_customer, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 10)
    return variant


@pytest.fixture
def sent(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(checkout, "_send_placed", lambda order, raw: calls.append((order, raw)))
    return calls


def build(cart, request, *, option="A", delivery="standard", key=None, user=None, fp=None):
    items = tuple(
        QuoteItem(i.variant_id, i.qty, i.gift_note, i.gift_wrap)
        for i in CartItem.objects.filter(cart=cart)
    )
    address = (
        Address()
        if delivery == "pickup"
        else Address(
            recipient="Maria", street="Via Roma 1", cap="50100", city="Firenze", province="FI"
        )
    )
    from apps.orders.cart import session as cart_session

    return PlaceOrderInput(
        items=items,
        contact=Contact(email="buyer@example.test", name="Buyer", phone="333"),
        address=address,
        delivery_method=delivery,
        payment_option=option,
        language="it",
        checkout_key=key or checkout_keys.issue(checkout_keys.binding(request)),
        quote_fingerprint=fp
        or fingerprint_for(items, option=option, delivery=delivery, cap="50100", user=user),
        terms_version="v",
        privacy_version="v",
        placed_ip_key="ip-1",
        placed_session_hash=cart_session.session_hash(request.session) or "",
        user=user,
    )


@pytest.fixture
def guest(stocked):
    req = SimpleNamespace(user=AnonymousUser(), session={})
    cart = selectors.current_cart(req, create=True)
    services.add_item(cart, stocked.pk, 2)
    return req, cart


def test_success_clears_the_cart_and_a_b_send_nothing(guest, sent):
    req, cart = guest
    placed = checkout.submit_checkout(build(cart, req), cart=cart)
    assert placed.order.status == "new" and placed.raw_token and not placed.replayed
    assert not CartItem.objects.filter(cart=cart).exists()
    assert sent == []


def test_option_c_sends_the_mails_once(stocked, sent):
    user = make_customer(verified=True)
    req = SimpleNamespace(user=user, session={})
    cart = selectors.current_cart(req, create=True)
    services.add_item(cart, stocked.pk, 2)
    inp = build(cart, req, option="C", delivery="pickup", user=user)
    placed = checkout.submit_checkout(inp, cart=cart)
    assert sent == [(placed.order, placed.raw_token)]


def test_replay_returns_the_order_keeps_the_cart_and_sends_nothing(stocked, sent):
    user = make_customer(verified=True)
    req = SimpleNamespace(user=user, session={})
    cart = selectors.current_cart(req, create=True)
    services.add_item(cart, stocked.pk, 2)
    inp = build(cart, req, option="C", delivery="pickup", user=user)
    first = checkout.submit_checkout(inp, cart=cart)
    services.add_item(cart, stocked.pk, 1)  # the customer shops on in another tab
    again = checkout.submit_checkout(inp, cart=cart)
    assert again.replayed and again.raw_token is None and again.order.pk == first.order.pk
    assert CartItem.objects.get(cart=cart).qty == 1
    assert len(sent) == 1 and Order.objects.count() == 1


def test_a_key_issued_to_another_binding_is_refused(guest, sent):
    req, cart = guest
    foreign = checkout_keys.issue("c:somebody-else")
    with pytest.raises(CheckoutKeyUsed):
        checkout.submit_checkout(build(cart, req, key=foreign), cart=cart)
    assert Order.objects.count() == 0 and CartItem.objects.filter(cart=cart).exists()


def test_a_refused_order_leaves_the_cart_untouched(guest, sent):
    req, cart = guest
    with pytest.raises(PriceChanged):
        checkout.submit_checkout(build(cart, req, fp="stale"), cart=cart)
    assert Order.objects.count() == 0 and CartItem.objects.get(cart=cart).qty == 2


def test_a_failing_mail_rolls_the_order_and_the_cart_clear_back(stocked, monkeypatch):
    def boom(order, raw):
        raise RuntimeError("queue down")

    monkeypatch.setattr(checkout, "_send_placed", boom)
    user = make_customer(verified=True)
    req = SimpleNamespace(user=user, session={})
    cart = selectors.current_cart(req, create=True)
    services.add_item(cart, stocked.pk, 2)
    with pytest.raises(RuntimeError):
        checkout.submit_checkout(
            build(cart, req, option="C", delivery="pickup", user=user), cart=cart
        )
    assert Order.objects.count() == 0 and CartItem.objects.get(cart=cart).qty == 2


def test_a_line_added_after_the_read_survives_a_successful_checkout(guest, sent, stocked, variant):
    req, cart = guest
    inp = build(cart, req)
    CartItem.objects.filter(cart=cart).update(qty=5)  # 3 more units added in another tab
    from apps.catalogue.models import Variant

    other = Variant.objects.exclude(pk=stocked.pk).first()
    checkout.submit_checkout(inp, cart=cart)
    left = CartItem.objects.get(cart=cart, variant_id=stocked.pk)
    assert left.qty == 3  # 5 in the cart, 2 were ordered
    assert other is None or not CartItem.objects.filter(cart=cart, variant=other).exists()


def test_logging_in_between_get_and_post_gets_the_session_changed_message(guest, sent):
    from apps.orders.cart import session as cart_session

    req, cart = guest
    user = make_customer(verified=True)
    guest_key = checkout_keys.issue(
        checkout_keys.binding_for(None, cart_session.session_hash(req.session))
    )
    inp = build(cart, req, key=guest_key, user=user)
    with pytest.raises(CheckoutKeyUsed, match="session changed"):
        checkout.submit_checkout(inp, cart=cart)
    assert Order.objects.count() == 0
