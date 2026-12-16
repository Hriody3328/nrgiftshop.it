# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-005 Build B4: whole flows over HTTP, then the staff services (T33, T34), money rule."""

import re

import pytest

from apps.orders import pin
from apps.orders.models import Order
from apps.orders.services import lifecycle
from apps.orders.tests.svc import make_customer
from apps.storefront.tests.test_checkout_views import (
    COST_SENTINEL,
    INLINE_SCRIPT,
    PAYPAL_UNCONFIGURED,
    STYLE_ATTR,
    _env,
    cart_for,
    category,
    coverage,
    form_data,
    make_product,
    owner,
    shop_ready,
    stocked,
    u,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def staff(make_user):
    return make_user("staff@example.test", "staff")


@PAYPAL_UNCONFIGURED
def test_a_order_done_page_has_no_pay_button_and_no_payment_form(client, stocked):
    cart_for(client, stocked)
    r = client.post(u("checkout"), form_data(client, stocked))
    done = client.get(r["Location"])
    html = done.text
    assert done.status_code == 200
    assert "Payment is not available yet" in html and "Your reservation is kept until" in html
    assert 'href="' + u("contact") in html  # the contact link
    assert "paypal" not in html.lower() and "hx-post" not in html
    for action in re.findall(r"<form[^>]*\saction=\"([^\"]*)\"", html):
        assert not re.search(r"pay|capture|checkout", action, re.I), (
            action
        )  # only search / language forms
    assert not re.search(r"<button[^>]*>[^<]*(pay|paga)", html, re.I)
    assert COST_SENTINEL not in html
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)
    assert done["Cache-Control"] == "no-store" and done["Referrer-Policy"] == "same-origin"
    assert Order.objects.get().status == "new"  # nothing marks it paid or confirmed


@PAYPAL_UNCONFIGURED
def test_b_order_done_page_is_the_same_waiting_page(client, stocked):
    user = make_customer()
    cart_for(client, stocked, user=user)
    r = client.post(
        u("checkout"), form_data(client, stocked, option="B", delivery="pickup", user=user)
    )
    assert r.status_code == 303
    done = client.get(r["Location"])
    assert "Payment is not available yet" in done.text and "paypal" not in done.text.lower()


def test_done_page_is_404_without_access(client, stocked):
    cart_for(client, stocked)
    r = client.post(u("checkout"), form_data(client, stocked))
    from django.test import Client

    assert Client().get(r["Location"]).status_code == 404
    assert client.get(u("checkout_done", "xyz")).status_code == 404


def test_t33_happy_path_c_over_http_then_staff_services(client, stocked, staff):
    coverage("50100")
    user = make_customer(verified=True)
    cart_for(client, stocked, user=user)
    r = client.post(
        u("checkout"),
        form_data(client, stocked, option="C", delivery="express", cap="50100", user=user),
    )
    assert r.status_code == 303
    done = client.get(r["Location"])
    order = Order.objects.get()
    assert order.payment_option == "C" and order.status == "new"
    assert "Order received" in done.text and u("order", order.number) in done.text
    assert COST_SENTINEL not in done.text and "paypal" not in done.text.lower()

    lifecycle.confirm_c(order, actor=staff)
    lifecycle.ship(order, actor=staff)
    order.refresh_from_db()
    lifecycle.collect_and_deliver(order, actor=staff, method="cash", amount=order.total)
    order.refresh_from_db()
    assert order.status == "delivered"

    page = client.get(u("order", order.number))
    assert page.status_code == 200 and "Delivered" in page.text and "Shipped" in page.text
    assert COST_SENTINEL not in page.text


def test_t34_pickup_order_shows_its_pin_on_the_tracking_page(client, stocked, staff):
    user = make_customer(verified=True)
    cart_for(client, stocked, user=user)
    r = client.post(
        u("checkout"), form_data(client, stocked, option="C", delivery="pickup", user=user)
    )
    assert r.status_code == 303
    order = Order.objects.get()
    lifecycle.confirm_c(order, actor=staff)
    lifecycle.ready(order, actor=staff)
    order.refresh_from_db()
    page = client.get(u("order", order.number))
    assert pin.pin_for(order.pk, order.pin_version) in page.text and "Pickup code" in page.text
    assert COST_SENTINEL not in page.text


def test_a_standard_delivery_order_has_no_pin_card(client, stocked):
    cart_for(client, stocked)
    client.post(u("checkout"), form_data(client, stocked))
    order = Order.objects.get()
    page = client.get(u("order", order.number))
    assert page.status_code == 200 and "Pickup code" not in page.text
    assert u("order_link") in page.text  # resend-link link
