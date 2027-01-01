"""T37 (Home part) and T38: Home cards per role, sentinel, query cap; menu items are real pages."""

# ruff: noqa: F403, F405

import pytest
from django.urls import resolve

from apps.orders import pin
from apps.orders.models import Order
from apps.orders.services import lifecycle
from apps.orders.tests.factories import make_order
from apps.portal import menu

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
COST = "7.77"
HOME = "/portal/"


@pytest.fixture
def costed(owner, staff, variant):
    stock_up(owner, variant, 10, cost=COST)
    order = confirmed_c(owner, staff, variant, qty=1)
    order = lifecycle.ready(order.pk, actor=staff)
    lifecycle.collect_and_deliver(
        order.pk,
        actor=staff,
        method="cash",
        amount=order.total,
        pin=pin.pin_for(order.pk, order.pin_version),
    )
    return Order.objects.get(pk=order.pk)


def test_access(client, customer, staff):
    assert client.get(HOME).status_code == 302
    client.force_login(customer)
    assert client.get(HOME).status_code == 403
    client.force_login(staff)
    assert client.get(HOME).status_code == 200


def test_cards_link_to_the_filtered_lists(staff_client, stocked):
    new_c(stocked)
    response = staff_client.get(HOME)
    html = response.content.decode()
    assert response.context["counts"].to_confirm == 1
    for href in (
        "/portal/orders/?f=to_confirm",
        "/portal/orders/?tab=confirmed",
        "/portal/orders/?f=due",
        "/portal/deliveries/",
        "/portal/orders/?f=cancel_requested",
        "/portal/stock/?show=low",
    ):
        assert f'href="{href}"' in html
    assert "no-store" in response["Cache-Control"]


def test_nothing_waiting(staff_client):
    assert "Nothing waiting" in staff_client.get(HOME).content.decode()


def test_owner_cards_are_owner_only(staff_client, owner_client, costed):
    staff_html = staff_client.get(HOME).content.decode()
    for text in ("Needs review", "Rate jumps", "Today's profit", "Owner"):
        assert text not in staff_html
    owner_html = owner_client.get(HOME).content.decode()
    for text in ("Needs review", "Rate jumps", "Today's profit"):
        assert text in owner_html
    assert "/portal/payments/review/" in owner_html


def test_sentinel_no_cost_or_profit_for_staff(staff_client, owner_client, costed):
    assert costed.status == "delivered"
    staff_html = staff_client.get(HOME).content.decode()
    assert COST not in staff_html and "17.23" not in staff_html
    assert "17.23" in owner_client.get(HOME).content.decode()


def test_latest_orders(staff_client):
    for n in range(7):
        make_order(number=f"NR-2000-{n + 100:06d}", name=f"Name{n}")
    response = staff_client.get(HOME)
    assert len(response.context["latest"]) == 5
    assert "Name6" in response.content.decode()


def test_query_budget(staff_client, owner_client, django_assert_max_num_queries, costed):
    staff_client.get(HOME)
    owner_client.get(HOME)
    # a fixed number: the charts read one aggregate each, never one per product or day
    with django_assert_max_num_queries(25):
        staff_client.get(HOME)
    with django_assert_max_num_queries(36):
        owner_client.get(HOME)


def test_the_menu_items_of_the_orders_area_are_real_pages(staff_client, owner_client):
    for key in ("home", "orders"):
        item = next(i for i in menu.all_items() if i.key == key)
        match = resolve(item.url)
        assert not getattr(match.func, "placeholder", False), key
        assert staff_client.get(item.url).status_code == 200
        assert owner_client.get(item.url).status_code == 200
    bottom = {i.key for i in menu.bottom_bar_for("staff")}
    assert "orders" in bottom
