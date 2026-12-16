# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-007 S1: My orders, the owner extras on the order page, cancel request, reorder
(T65, T66, T68, T73, T74)."""

import pytest
from django.utils import timezone

from apps.orders.cart.selectors import current_cart
from apps.orders.models import CartItem, Order, Payment
from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.orders.tests.svc import make_customer, paypal_in, place, stock_up
from apps.storefront.tests.account_helpers import INLINE_SCRIPT, STYLE_ATTR, _account_env, u

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def stocked(owner, make_product):
    item = make_product("Rosa").variants.get()
    stock_up(owner, item, 50)
    return item


def _order(stocked, user=None, *, paid=False, **kw):
    """An order; `paid` settles it in full so it does not count against the open-unpaid limit."""
    order = place((stocked, 2), user=user, **kw).order
    return paypal_in(order, order.total) if paid else order


# --- T65 ---------------------------------------------------------------------------------------
def test_orders_list_empty_state(client):
    client.force_login(make_customer())
    html = client.get(u("account_orders")).text
    assert "No orders yet." in html and u("shop") in html


def test_orders_list_shows_only_own_orders_newest_first(client, stocked):
    mine = make_customer()
    first = _order(stocked, mine, ip="a", session="a")
    second = _order(stocked, mine, ip="b", session="b")
    stranger = _order(stocked, make_customer(), ip="c", session="c")
    guest = _order(stocked, None, ip="d", session="d")
    client.force_login(mine)
    html = client.get(u("account_orders")).text
    assert second.number in html and first.number in html
    assert html.index(second.number) < html.index(first.number)
    assert stranger.number not in html and guest.number not in html
    assert u("order", first.number) in html
    assert "Unpaid" in html


def test_orders_list_payment_badge(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    paypal_in(order, "10.00")
    client.force_login(mine)
    assert "Deposit paid" in client.get(u("account_orders")).text


def test_orders_pagination_and_out_of_range(client, stocked):
    mine = make_customer()
    for i in range(11):
        _order(stocked, mine, paid=True, ip=f"ip{i}", session=f"s{i}")
    client.force_login(mine)
    page1 = client.get(u("account_orders")).text
    assert "?page=2" in page1 and "1 / 2" in page1
    assert client.get(u("account_orders") + "?page=2").status_code == 200
    assert client.get(u("account_orders") + "?page=3").status_code == 404
    assert client.get(u("account_orders") + "?page=abc").status_code == 404
    assert client.get(u("account_orders") + "?page=0").status_code == 404


# --- T66 ---------------------------------------------------------------------------------------
def test_owner_sees_extras_and_no_internal_text(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    Payment.objects.create(
        order=order,
        kind="payment",
        method="paypal",
        amount="10.00",
        paypal_capture_id="CAPTURE-ID-777",
        verified_at=timezone.now(),
        note="STAFF-NOTE-XYZ",
        reference="REF-SECRET-123",
    )
    client.force_login(mine)
    r = client.get(u("order", order.number))
    html = r.text
    assert r.status_code == 200
    assert "Delivery address" in html and "Via Roma 1" in html
    assert "Payments" in html and "PayPal" in html
    assert "Order again" in html and "Receipt" in html and "Contact us" in html
    assert "Request cancellation" in html
    assert "STAFF-NOTE-XYZ" not in html and "REF-SECRET-123" not in html
    assert "CAPTURE-ID-777" not in html
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


def test_guest_with_a_grant_does_not_see_the_extras(client, stocked):
    placed = place((stocked, 2), user=None)
    client.get(u("order", placed.order.number) + f"?t={placed.raw_token}")
    r = client.get(u("order", placed.order.number))
    assert r.status_code == 200
    assert "Request cancellation" not in r.text and "Order again" not in r.text
    assert "What you can do" not in r.text


def test_cancel_request_records_and_shows_the_pill(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    client.force_login(mine)
    r = client.post(u("order_cancel_request", order.number), {"reason": "Changed my mind"})
    assert r.status_code == 303 and r["Location"] == u("order", order.number)
    order.refresh_from_db()
    assert order.cancel_requested_at is not None and order.status == "new"
    html = client.get(r["Location"]).text
    assert "We have received your request" in html
    assert html.count("Cancellation requested") >= 2  # the pill and the timeline (T74)
    assert "Send cancellation request" not in html


def test_cancel_request_repeat_is_idempotent(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    client.force_login(mine)
    client.post(u("order_cancel_request", order.number), {"reason": ""})
    r = client.post(u("order_cancel_request", order.number), {"reason": ""})
    assert r.status_code == 303
    assert "already asked" in client.get(r["Location"]).text


def test_cancel_request_reason_too_long_is_422_and_keeps_text(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    client.force_login(mine)
    r = client.post(u("order_cancel_request", order.number), {"reason": "x" * 301})
    assert r.status_code == 422
    assert "Ensure this value has at most 300" in r.text
    order.refresh_from_db()
    assert order.cancel_requested_at is None


def test_cancel_request_of_a_shipped_order_is_409(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    Order.objects.filter(pk=order.pk).update(status="shipped")
    client.force_login(mine)
    r = client.post(u("order_cancel_request", order.number), {"reason": ""})
    assert r.status_code == 409 and "can no longer be cancelled" in r.text


def test_cancel_request_by_a_non_owner_is_404(client, stocked):
    order = _order(stocked, make_customer())
    client.force_login(make_customer())
    assert client.post(u("order_cancel_request", order.number), {"reason": ""}).status_code == 404
    order.refresh_from_db()
    assert order.cancel_requested_at is None
    client.logout()
    assert client.post(u("order_cancel_request", order.number), {}).status_code == 302  # anon


def test_cancel_request_is_rate_limited(client, stocked):
    mine = make_customer()
    orders = [_order(stocked, mine, paid=True, ip=f"i{n}", session=f"s{n}") for n in range(6)]
    client.force_login(mine)
    codes = [
        client.post(u("order_cancel_request", o.number), {"reason": ""}).status_code for o in orders
    ]
    assert codes == [303] * 5 + [429]


def test_cancel_needs_post(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    client.force_login(mine)
    assert client.get(u("order_cancel_request", order.number)).status_code == 405


# --- T68 ---------------------------------------------------------------------------------------
def test_reorder_puts_the_items_in_the_cart(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    client.force_login(mine)
    r = client.post(u("order_reorder", order.number))
    assert r.status_code == 303 and r["Location"] == u("cart")
    assert CartItem.objects.filter(cart__user=mine, variant=stocked, qty=2).exists()


def test_reorder_notice_shows_once_on_the_cart_page(client, stocked):
    mine = make_customer()
    order = _order(stocked, mine)
    client.force_login(mine)
    r = client.post(u("order_reorder", order.number), follow=True)
    html = r.content.decode()
    assert html.count("The items are in your cart at today&#x27;s prices.") == 1
    assert html.count('class="flash-msgs"') == 1 and 'aria-live="polite"' in html
    # shown once: the next page has no message left
    assert "flash-msgs" not in client.get(u("cart")).content.decode()


def test_reorder_with_nothing_available_returns_to_the_order(client, stocked, owner):
    mine = make_customer()
    order = _order(stocked, mine)
    from apps.catalogue.models import Product

    Product.objects.filter(pk=stocked.product_id).update(active=False)
    client.force_login(mine)
    r = client.post(u("order_reorder", order.number))
    assert r.status_code == 303 and r["Location"] == u("order", order.number)
    assert not CartItem.objects.filter(cart__user=mine).exists()
    assert "Not available right now" in client.get(r["Location"]).text


def test_reorder_of_a_foreign_order_is_404(client, stocked):
    order = _order(stocked, make_customer())
    client.force_login(make_customer())
    assert client.post(u("order_reorder", order.number)).status_code == 404
    assert client.get(u("order_reorder", order.number)).status_code == 405


# --- T73 ---------------------------------------------------------------------------------------
def test_contact_order_prefill_only_for_own_orders(client, stocked):
    mine, other = make_customer(), make_customer()
    mine_order, other_order = _order(stocked, mine), _order(stocked, other, ip="z", session="z")
    client.force_login(mine)
    assert (
        f"Order: {mine_order.number}"
        in client.get(u("contact") + f"?order={mine_order.number}").text
    )
    page = client.get(u("contact") + f"?order={other_order.number}").text
    assert f"Order: {other_order.number}" not in page
    client.logout()
    page = client.get(u("contact") + f"?order={mine_order.number}").text
    assert f"Order: {mine_order.number}" not in page


def test_another_customer_cannot_open_the_order_page_or_its_actions(client, stocked):  # S03 (T66)
    order = _order(stocked, make_customer())
    other = make_customer()
    client.force_login(other)
    r = client.get(u("order", order.number))
    assert r.status_code == 404
    assert "Via Roma 1" not in r.text and "Maria Rossi" not in r.text
    assert client.get(u("order_receipt", order.number)).status_code == 404
    assert client.post(u("order_reorder", order.number)).status_code == 404
    assert not CartItem.objects.exists()
    # a guessed token does not turn a customer into the owner either
    assert client.get(u("order", order.number) + "?t=" + "x" * 40).status_code == 404
