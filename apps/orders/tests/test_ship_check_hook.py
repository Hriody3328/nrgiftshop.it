"""`lifecycle.ship` runs the ship check under the order lock (plan-008 T19, R7)."""

import pytest
from django.db import connection

from apps.orders import hooks
from apps.orders.errors import TransitionRefused
from apps.orders.services import lifecycle
from apps.orders.tests.svc import confirmed_c_express, stock_up

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_ready")]


@pytest.fixture(autouse=True)
def _own_hooks():
    saved = hooks.registered_hooks()
    yield
    hooks.restore_hooks(saved)


@pytest.fixture
def express(owner, staff, variant):
    stock_up(owner, variant, 20)
    return confirmed_c_express(owner, staff, variant)


def test_a_registered_check_refuses_even_without_ship_order(express, staff):
    def refuse(order):
        raise TransitionRefused("needs tracking")

    hooks.register_ship_check(refuse)
    with pytest.raises(TransitionRefused, match="needs tracking"):
        lifecycle.ship(express, actor=staff)
    express.refresh_from_db()
    assert express.status == "confirmed" and express.shipped_at is None


def test_the_check_runs_under_the_order_lock_with_the_fresh_order(express, staff):
    seen = {}

    def spy(order):
        seen["status"] = order.status
        seen["in_tx"] = connection.in_atomic_block

    hooks.register_ship_check(spy)
    lifecycle.ship(express, actor=staff)
    assert seen == {"status": "confirmed", "in_tx": True}
    express.refresh_from_db()
    assert express.status == "shipped"


def test_no_check_means_no_objection(express, staff):
    hooks.clear_hooks()
    lifecycle.ship(express, actor=staff)
    express.refresh_from_db()
    assert express.status == "shipped"
