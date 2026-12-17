"""T25: the tracking page shows carrier + link only to viewers, when Shipped / Delivered."""

import pytest
from django.urls import reverse

from apps.fulfilment.selectors import tracking_for_customer
from apps.fulfilment.services import shipping
from apps.orders.models import Order

pytestmark = pytest.mark.django_db


def _shipped(staff, make_confirmed):
    order = make_confirmed()
    shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    order.refresh_from_db()
    return order


def _login(client, order):
    client.force_login(order.user)


def test_selector_only_for_shipped_and_delivered(staff, make_confirmed):
    order = make_confirmed()
    assert tracking_for_customer(order) is None
    shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    order.refresh_from_db()
    info = tracking_for_customer(order)
    assert info is not None and info.carrier_name == "BRT" and info.tracking_number == "ABC-1234"
    assert info.tracking_url.startswith("https://")
    Order.objects.filter(pk=order.pk).update(status="cancelled")
    order.refresh_from_db()
    assert tracking_for_customer(order) is None


def test_page_shows_the_block_to_a_viewer(client, staff, make_confirmed, settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True
    order = _shipped(staff, make_confirmed)
    _login(client, order)
    html = client.get(reverse("storefront:order", args=[order.number])).content.decode()
    assert "ABC-1234" in html and "BRT" in html and "mybrt.it" in html


def test_page_hides_it_from_others(client, staff, make_confirmed):
    order = _shipped(staff, make_confirmed)
    assert client.get(reverse("storefront:order", args=[order.number])).status_code == 404


def test_no_block_before_shipping(client, staff, make_confirmed, settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True
    order = make_confirmed()
    _login(client, order)
    html = client.get(reverse("storefront:order", args=[order.number])).content.decode()
    assert "Tracking number" not in html and "Numero di tracciamento" not in html


def test_declined_pill_on_the_order_page(client, staff, make_confirmed, settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True
    from django.utils import timezone

    order = make_confirmed()
    Order.objects.filter(pk=order.pk).update(
        cancel_requested_at=timezone.now(),
        cancel_request_closed_at=timezone.now(),
        cancel_request_outcome="declined",
    )
    _login(client, order)
    html = client.get(reverse("storefront:order", args=[order.number])).content.decode()
    assert "st-cancel_request_declined" in html
    assert "st-cancel_requested" not in html
