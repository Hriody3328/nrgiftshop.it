# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-024: a counter sale that was never delivered has no customer pages, as "My orders" does
not list it; once delivered it has them."""

import pytest
from django.urls import reverse
from django.utils import translation

from apps.orders.services import counter_paypal
from apps.orders.tests.conftest import (
    category,
    customer,
    make_product,
    owner,
    shop_ready,
    variant,
)
from apps.orders.tests.counter_paypal_helpers import hold
from apps.orders.tests.svc import stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
PAGES = ("order", "checkout_done", "order_receipt", "order_pay")


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses."""

    in_atomic_block = False

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _limiter(monkeypatch):
    from apps.core import ratelimit
    from apps.core.models import RateBucket

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    RateBucket.objects.all().delete()


def url(name: str, number: str) -> str:
    with translation.override("it"):
        return reverse(f"storefront:{name}", args=[number])


def test_a_linked_customer_sees_a_counter_sale_only_once_delivered(
    client, customer, owner, variant
):
    stock_up(owner, variant, 5)
    order = hold(owner, (variant, 1), customer=customer)
    client.force_login(customer)
    for name in PAGES:
        r = client.get(url(name, order.number))
        if name == "checkout_done":  # a known or unknown number: always on to the order page
            assert r["Location"] == url("order", order.number)
        else:
            assert r.status_code == 404, name
    for name in ("order_reorder", "order_cancel_request"):
        assert client.post(url(name, order.number)).status_code == 404, name
    counter_paypal.switch_payment(order, method="cash", actor=owner)
    for name in ("order", "order_receipt"):
        assert client.get(url(name, order.number)).status_code == 200, name
