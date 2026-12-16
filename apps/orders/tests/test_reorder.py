"""reorder_into_cart (plan-007 F13; T37)."""

from decimal import Decimal

import pytest

from apps.catalogue.models import Product
from apps.orders.cart import services as cart_services
from apps.orders.cart.reorder import reorder_into_cart
from apps.orders.cart.selectors import cart_view
from apps.orders.models import Cart, CartItem
from apps.orders.services.cancel_request import OrderNotFound
from apps.orders.tests.factories import make_line, make_order
from apps.orders.tests.svc import make_customer, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture(autouse=True)
def cart_open(settings):
    settings.STOREFRONT_CART_ENABLED = True


def past_order(user, *pairs, **line_kw):
    order = make_order(user=user, email=user.email)
    for variant, qty in pairs:
        make_line(order, variant, qty=qty, unit_price=D("20.00"), **line_kw)
    return order


def test_reorder_uses_current_prices_and_skips_gift_notes(owner, variant):
    stock_up(owner, variant, 10)
    me = make_customer()
    order = past_order(me, (variant, 2), gift_note="for Anna", gift_wrap=True)
    result = reorder_into_cart(order=order, user=me)
    assert result.added and not result.skipped and not result.capped and not result.cart_full
    item = CartItem.objects.get(cart__user=me)
    assert (item.qty, item.gift_note, item.gift_wrap) == (2, "", True)
    line = cart_view(Cart.objects.get(user=me)).lines[0]
    assert line.unit_price == D("25.00")  # today's price, not the 20.00 of the old order


def test_short_and_unavailable_items_are_skipped(owner, variant, variant2, make_product):
    stock_up(owner, variant, 5)
    # variant2: no stock at all; variant3: product switched off
    gone = make_product("Giglio").variants.get()
    stock_up(owner, gone, 5)
    Product.objects.filter(pk=gone.product_id).update(active=False)
    me = make_customer()
    order = past_order(me, (variant, 1), (variant2, 1), (gone, 1))
    result = reorder_into_cart(order=order, user=me)
    assert len(result.added) == 1 and len(result.skipped) == 2
    assert CartItem.objects.filter(cart__user=me).count() == 1


def test_quantity_above_stock_is_added_as_far_as_it_fits(owner, variant):
    stock_up(owner, variant, 3)
    me = make_customer()
    result = reorder_into_cart(order=past_order(me, (variant, 5)), user=me)
    assert len(result.capped) == 1 and not result.skipped
    assert CartItem.objects.get(cart__user=me).qty == 3


def test_stops_when_the_cart_is_full(owner, variant, variant2, monkeypatch):
    stock_up(owner, variant, 5)
    stock_up(owner, variant2, 5)
    monkeypatch.setattr(cart_services, "MAX_CART_LINES", 1)
    me = make_customer()
    result = reorder_into_cart(order=past_order(me, (variant, 1), (variant2, 1)), user=me)
    assert result.cart_full and len(result.added) == 1 and len(result.skipped) == 1


def test_only_the_owner_can_reorder(owner, variant):
    stock_up(owner, variant, 5)
    order = past_order(make_customer(), (variant, 1))
    with pytest.raises(OrderNotFound):
        reorder_into_cart(order=order, user=make_customer())
    with pytest.raises(OrderNotFound):
        reorder_into_cart(order=make_order(), user=make_customer())
    assert not CartItem.objects.exists()


def test_needs_the_cart_switch(settings, owner, variant):
    from apps.orders.errors import TransitionRefused

    settings.STOREFRONT_CART_ENABLED = False
    me = make_customer()
    with pytest.raises(TransitionRefused):
        reorder_into_cart(order=past_order(me, (variant, 1)), user=me)
