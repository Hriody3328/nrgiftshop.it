"""Fix round 2 (FX3), counter sale: a replayed sale key is reported by the service (D)."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import pytest

from apps.orders.models import Order
from apps.orders.tests.svc import stock_up
from apps.payments.tests.conftest import (  # noqa: F401  (fixtures shared with the payments tests)
    category,
    customer,
    fake_paypal,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
    variant2,
)
from apps.portal.tests.test_counter_sale import english, sale_post  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
SALE = "/portal/counter-sale/"


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 60)
    return variant


def test_replay_with_the_same_total_and_another_method_says_so(client, staff, stocked):
    client.force_login(staff)
    first = sale_post(stocked, qty=1, method="cash")
    done = client.post(SALE, first)
    assert done.status_code == 303 and "replay" not in done["Location"]
    again = sale_post(stocked, qty=1, sale_key=first["sale_key"], method="bank_transfer")
    again["reference"] = "CRO123"
    replay = client.post(SALE, again)
    assert replay.status_code == 303 and replay["Location"].endswith("?replay=1")
    html = client.get(replay["Location"]).content.decode()
    order = Order.objects.get()
    assert f"This sale was already completed as {order.number}." in html
    assert "Cash" in html  # the page shows how the first sale was paid
    assert Order.objects.count() == 1
