"""Cart domain: identity, add / set / remove caps, ownership (V23), merge on login (T29, T29b),
`drop_unbuyable`, the view, pruning, the DB constraints."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.orders import gate
from apps.orders.cart import selectors, services
from apps.orders.cart import session as cart_session
from apps.orders.errors import QuoteRefused, ValidationFailed
from apps.orders.models import Cart, CartItem
from apps.orders.tests.svc import make_customer, stock_up
from apps.shop.models import ShopSettings
from apps.stock.errors import ShortStockError

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def guest_request():
    return SimpleNamespace(user=AnonymousUser(), session={})


def user_request(user, session=None):
    return SimpleNamespace(user=user, session=session if session is not None else {})


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 10)
    return variant


@pytest.fixture
def stocked2(owner, variant2):
    stock_up(owner, variant2, 10)
    return variant2


def guest_cart():
    return selectors.current_cart(guest_request(), create=True)


def test_current_cart_writes_nothing_without_create():
    req = guest_request()
    assert selectors.current_cart(req) is None
    assert req.session == {} and Cart.objects.count() == 0
    assert selectors.cart_count(req) == 0


def test_current_cart_guest_and_user():
    req = guest_request()
    cart = selectors.current_cart(req, create=True)
    assert cart is not None and cart.user_id is None
    assert cart.session_hash == cart_session.session_hash(req.session)
    assert selectors.current_cart(req) == cart
    user = make_customer()
    ucart = selectors.current_cart(user_request(user, req.session), create=True)
    assert ucart is not None and ucart.user_id == user.pk and ucart != cart


def test_one_owner_check_constraint():
    with pytest.raises(IntegrityError), transaction.atomic():
        Cart.objects.create()
    with pytest.raises(IntegrityError), transaction.atomic():
        Cart.objects.create(user=make_customer(), session_hash="x" * 64)


def test_add_item_sums_and_counts(stocked):
    cart = guest_cart()
    assert services.add_item(cart, stocked.pk, 2).qty == 2
    added = services.add_item(cart, stocked.pk, 3, gift_note=" Ciao ", gift_wrap=True)
    assert (added.qty, added.capped_to) == (5, None)
    item = CartItem.objects.get(cart=cart)
    assert (item.qty, item.gift_note, item.gift_wrap) == (5, "Ciao", True)
    req = guest_request()
    assert selectors.cart_count(req) == 0  # a fresh session has no cart


def test_add_item_caps_at_stock_and_max_line_qty(stocked):
    cart = guest_cart()
    ShopSettings.objects.filter(pk=1).update(max_line_qty=4)
    added = services.add_item(cart, stocked.pk, 3)
    assert (added.qty, added.capped_to) == (3, None)
    added = services.add_item(cart, stocked.pk, 3)
    assert (added.qty, added.capped_to) == (4, 4)
    ShopSettings.objects.filter(pk=1).update(max_line_qty=50)
    added = services.add_item(cart, stocked.pk, 20)
    assert (added.qty, added.capped_to) == (10, 10)  # only 10 in stock


def test_sold_out_unbuyable_and_bad_input_are_refused(owner, stocked, make_product):
    cart = guest_cart()
    empty = make_product("Vuoto").variants.get()
    type(empty.product).objects.filter(pk=empty.product_id).update(active=True)
    with pytest.raises(ShortStockError):
        services.add_item(cart, empty.pk, 1)
    with pytest.raises(QuoteRefused):
        services.add_item(cart, 999999, 1)
    for bad in (0, -1, 100):
        with pytest.raises(ValidationFailed):
            services.add_item(cart, stocked.pk, bad)
    with pytest.raises(ValidationFailed):
        services.add_item(cart, stocked.pk, 1, gift_note="x" * 201)
    stocked.product.__class__.objects.filter(pk=stocked.product_id).update(active=False)
    with pytest.raises(QuoteRefused):
        services.add_item(cart, stocked.pk, 1)
    assert CartItem.objects.count() == 0


def test_a_cart_has_at_most_20_lines(owner, make_product):
    cart = guest_cart()
    for n in range(21):
        v = make_product(f"P{n}").variants.get()
        stock_up(owner, v, 1)
        if n < 20:
            services.add_item(cart, v.pk, 1)
        else:
            with pytest.raises(ValidationFailed):
                services.add_item(cart, v.pk, 1)
    assert CartItem.objects.filter(cart=cart).count() == 20


def test_t29b_another_carts_variant_is_not_found(stocked, stocked2):
    mine, other = guest_cart(), Cart.objects.create(session_hash="o" * 64)
    CartItem.objects.create(cart=other, variant=stocked2, qty=1)
    with pytest.raises(CartItem.DoesNotExist):
        services.set_item(mine, stocked2.pk, 3)
    with pytest.raises(CartItem.DoesNotExist):
        services.remove_item(mine, stocked2.pk)
    assert CartItem.objects.get(cart=other).qty == 1


def test_set_and_remove(stocked):
    cart = guest_cart()
    services.add_item(cart, stocked.pk, 1)
    added = services.set_item(cart, stocked.pk, 99)
    assert (added.qty, added.capped_to) == (10, 10)
    services.set_item(cart, stocked.pk, 2, gift_note="Per te")
    services.set_item(cart, stocked.pk, 3)  # gift fields untouched
    item = CartItem.objects.get(cart=cart)
    assert (item.qty, item.gift_note) == (3, "Per te")
    services.remove_item(cart, stocked.pk)
    assert not CartItem.objects.filter(cart=cart).exists()


def test_drop_unbuyable_removes_and_reports(stocked, stocked2):
    cart = guest_cart()
    services.add_item(cart, stocked.pk, 1)
    services.add_item(cart, stocked2.pk, 1)
    type(stocked2).objects.filter(pk=stocked2.pk).update(active=False)
    notices = services.drop_unbuyable(cart)
    assert len(notices) == 1 and "Tulipano" in notices[0]
    assert list(CartItem.objects.filter(cart=cart).values_list("variant_id", flat=True)) == [
        stocked.pk
    ]
    assert services.drop_unbuyable(cart) == []


def test_clear_empties_the_cart(stocked):
    cart = guest_cart()
    services.add_item(cart, stocked.pk, 1)
    services.clear(cart)
    assert not CartItem.objects.filter(cart=cart).exists()


# --- merge on login (T29) ------------------------------------------------------------------
def _login_merge(user, session):
    services.merge_on_login(None, user_request(user, session), user)


def test_t29_merge_sums_and_caps_at_stock(stocked, stocked2):
    req = guest_request()
    guest = selectors.current_cart(req, create=True)
    services.add_item(guest, stocked.pk, 7)
    services.add_item(guest, stocked2.pk, 2, gift_note="guest note")
    user = make_customer()
    mine = Cart.objects.create(user=user)
    CartItem.objects.create(cart=mine, variant=stocked, qty=6, gift_note="my note")
    sid_before = cart_session.cart_id(req.session)
    _login_merge(user, req.session)
    items = {i.variant_id: i for i in CartItem.objects.filter(cart=mine)}
    assert items[stocked.pk].qty == 10  # 6 + 7 capped at the 10 in stock
    assert items[stocked.pk].gift_note == "my note"  # the account wins
    assert (items[stocked2.pk].qty, items[stocked2.pk].gift_note) == (2, "guest note")
    assert not Cart.objects.filter(pk=guest.pk).exists()
    assert cart_session.cart_id(req.session) == sid_before
    assert selectors.current_cart(user_request(user, req.session)) == mine


def test_t29_merge_caps_at_max_line_qty(stocked):
    ShopSettings.objects.filter(pk=1).update(max_line_qty=8)
    req = guest_request()
    guest = selectors.current_cart(req, create=True)
    services.add_item(guest, stocked.pk, 5)
    user = make_customer()
    CartItem.objects.create(cart=Cart.objects.create(user=user), variant=stocked, qty=5)
    _login_merge(user, req.session)
    assert CartItem.objects.get(cart__user=user).qty == 8


def test_merge_without_a_guest_cart_changes_nothing(stocked):
    user = make_customer()
    mine = Cart.objects.create(user=user)
    CartItem.objects.create(cart=mine, variant=stocked, qty=2)
    _login_merge(user, {})
    _login_merge(user, {"cart_id": "never-used"})
    assert [i.qty for i in CartItem.objects.filter(cart=mine)] == [2]


def test_merge_drops_unbuyable_guest_lines(stocked, stocked2):
    req = guest_request()
    guest = selectors.current_cart(req, create=True)
    services.add_item(guest, stocked.pk, 1)
    services.add_item(guest, stocked2.pk, 1)
    type(stocked2).objects.filter(pk=stocked2.pk).update(active=False)
    user = make_customer()
    _login_merge(user, req.session)
    assert list(CartItem.objects.filter(cart__user=user).values_list("variant_id", flat=True)) == [
        stocked.pk
    ]


def test_the_login_signal_merges(stocked, client):
    user = make_customer()
    # the test client keeps its own session: put a guest cart in it, then log in
    session = client.session
    session["cart_id"] = "sid-1"
    session.save()
    guest = Cart.objects.create(session_hash=cart_session.session_hash(session))
    CartItem.objects.create(cart=guest, variant=stocked, qty=2)
    client.force_login(user)
    assert CartItem.objects.get(cart__user=user).qty == 2
    assert not Cart.objects.filter(pk=guest.pk).exists()


# --- view, pruning, gate -------------------------------------------------------------------
def test_cart_view_prices_with_the_engine(stocked):
    cart = guest_cart()
    services.add_item(cart, stocked.pk, 2)
    view = selectors.cart_view(cart)
    assert view.count == 2 and len(view.lines) == 1
    ln = view.lines[0]
    assert (ln.name, ln.unit_price, ln.line_total, ln.max_qty) == (
        "Rosa",
        D("25.00"),
        D("50.00"),
        10,
    )
    assert view.quote.subtotal == D("50.00") and view.quote.ok
    assert view.free_ship_left is not None and view.free_ship_left >= 0


def test_cart_view_flags_short_stock_and_unbuyable(stocked):
    cart = guest_cart()
    services.add_item(cart, stocked.pk, 5)
    ShopSettings.objects.filter(pk=1).update(max_line_qty=50)
    CartItem.objects.filter(cart=cart).update(qty=50)  # stock is 10
    view = selectors.cart_view(cart)
    assert view.lines[0].error == "short_stock" and view.notices
    empty = selectors.cart_view(None)
    assert empty.lines == [] and not empty.quote.ok


def test_prune_stale_deletes_old_carts_only(stocked):
    old = Cart.objects.create(session_hash="a" * 64)
    CartItem.objects.create(cart=old, variant=stocked, qty=1)
    fresh = Cart.objects.create(session_hash="b" * 64)
    Cart.objects.filter(pk=old.pk).update(updated_at=timezone.now() - timedelta(days=31))
    assert services.prune_stale().startswith("deleted")
    assert list(Cart.objects.values_list("pk", flat=True)) == [fresh.pk]
    assert not CartItem.objects.exists()


def test_gate_flags(settings):
    settings.STOREFRONT_CART_ENABLED = False
    settings.ORDERS_CHECKOUT_OPEN = False
    settings.ORDERS_CHECKOUT_DEV_PREVIEW = True
    settings.DEBUG = False
    assert not gate.cart_enabled() and not gate.checkout_open()
    settings.DEBUG = True
    assert gate.checkout_open()
    settings.DEBUG = False
    settings.ORDERS_CHECKOUT_OPEN = True
    settings.STOREFRONT_CART_ENABLED = True
    assert gate.cart_enabled() and gate.checkout_open()


def test_w003_when_checkout_is_open_but_the_cart_is_off(settings):
    from apps.orders.checks import check_cart_for_checkout

    settings.ORDERS_CHECKOUT_OPEN = True
    settings.STOREFRONT_CART_ENABLED = False
    assert [w.id for w in check_cart_for_checkout(None)] == ["orders.W003"]
    settings.STOREFRONT_CART_ENABLED = True
    assert check_cart_for_checkout(None) == []


def test_added_and_cartline_tell_stock_from_line_limit(stocked):
    cart = guest_cart()
    ShopSettings.objects.filter(pk=1).update(max_line_qty=4)
    added = services.add_item(cart, stocked.pk, 9)
    assert (added.qty, added.capped_to, added.capped_by) == (4, 4, "line")
    assert selectors.cart_view(cart).lines[0].cap_reason == "line"
    ShopSettings.objects.filter(pk=1).update(max_line_qty=50)
    added = services.set_item(cart, stocked.pk, 30)
    assert (added.qty, added.capped_to, added.capped_by) == (10, 10, "stock")
    assert selectors.cart_view(cart).lines[0].cap_reason == "stock"


def test_merge_overflow_is_reported_once(stocked, stocked2, monkeypatch):
    req = guest_request()
    guest = selectors.current_cart(req, create=True)
    services.add_item(guest, stocked.pk, 1)
    services.add_item(guest, stocked2.pk, 1)
    user = make_customer()
    mine = Cart.objects.create(user=user)
    CartItem.objects.create(cart=mine, variant=stocked, qty=1)
    monkeypatch.setattr(services, "MAX_CART_LINES", 1)  # the account cart is already "full"
    _login_merge(user, req.session)
    assert CartItem.objects.filter(cart=mine).count() == 1
    (notice,) = services.pop_merge_notices(req.session)
    assert stocked2.product.name_it in notice or stocked2.product.name_en in notice
    assert services.pop_merge_notices(req.session) == []


def test_free_ship_left_counts_the_coupon_discount(stocked):
    from apps.orders.pricing_providers import (
        isolated_registry,
        register_facts_loader,
        register_provider,
    )
    from apps.orders.tests.pricing_helpers import FakeCoupon

    ShopSettings.objects.filter(pk=1).update(free_shipping_threshold=D("48.00"))
    cart = guest_cart()
    services.add_item(cart, stocked.pk, 2)  # subtotal 50.00
    assert selectors.cart_view(cart).free_ship_left == D("0.00")
    with isolated_registry():
        provider = FakeCoupon()
        register_provider("coupon", provider)
        register_facts_loader("coupon", provider.loader)
        view = selectors.cart_view(cart, coupon_code="TEN")  # goods 50.00 - 5.00 = 45.00
        assert view.quote.coupon_discount == D("5.00")
        assert view.free_ship_left == D("3.00") and view.quote.shipping_fee == D("5.90")
        assert view.quote.total_savings == D("5.00")
