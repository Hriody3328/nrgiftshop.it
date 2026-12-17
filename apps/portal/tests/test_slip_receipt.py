"""T36: the packing slip and the receipt."""

# ruff: noqa: F403, F405

import re

import pytest

from apps.core.money import format_eur
from apps.orders.models import Order, OrderLine
from apps.orders.tests.factories import make_order

from .orders_fixtures import *

pytestmark = pytest.mark.django_db


@pytest.fixture
def gifted(stocked):
    order = new_c(stocked, qty=2)
    OrderLine.objects.filter(order=order).update(gift_wrap=True, gift_note="For Nonna, with love")
    return Order.objects.get(pk=order.pk)


def test_slip_has_no_prices_and_boxes_the_gift_note(staff_client, gifted):
    response = staff_client.get(url_of("order_slip", gifted))
    html = response.content.decode()
    assert response.status_code == 200
    assert "For Nonna, with love" in html and "o-gift-box" in html and "Gift wrap" in html
    for line in OrderLine.objects.filter(order=gifted):
        assert f"{line.unit_price}" not in html.replace(" ", "")
    assert "€" not in html
    assert "data-print" in html


def test_receipt_totals_and_non_fiscal(staff_client, gifted):
    response = staff_client.get(url_of("order_receipt", gifted))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Non-fiscal document" in html
    assert "For Nonna" not in html  # no gift notes on a receipt
    assert format_eur(gifted.total) in html
    assert "data-print" in html


def test_receipt_of_a_counter_sale(owner_client):
    order = make_order(number="NR-2000-000555", channel="store", status="delivered")
    assert owner_client.get(url_of("order_receipt", order)).status_code == 200


def test_no_inline_script_or_style_and_headers(staff_client, gifted):
    for name in ("order_slip", "order_receipt"):
        response = staff_client.get(url_of(name, gifted))
        html = response.content.decode()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
        assert "<style" not in html and ' style="' not in html and " onclick=" not in html
        assert "no-store" in response["Cache-Control"]
        assert "print.js" in html


def test_access_and_404(client, customer, staff, gifted):
    assert client.get(url_of("order_slip", gifted)).status_code == 302
    client.force_login(customer)
    assert client.get(url_of("order_receipt", gifted)).status_code == 403
    client.force_login(staff)
    assert client.get("/portal/orders/NR-2000-999999/slip/").status_code == 404
    assert client.get("/portal/orders/NR-2000-999999/receipt/").status_code == 404
