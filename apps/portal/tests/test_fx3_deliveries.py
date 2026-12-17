"""Fix round 2 (FX3), bulk "Out for delivery": every refusal names its order (G)."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import pytest
from django.urls import reverse

from apps.orders.services import review
from apps.orders.tests.svc import confirmed_c_express, stock_up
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
from apps.portal.tests.test_counter_sale import english  # noqa: F401
from apps.portal.tests.test_money_panel_manual import messages_of

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 60)
    return variant


def test_two_refused_orders_give_two_messages_each_naming_its_order(client, owner, staff, stocked):
    from apps.shop.models import CapKind, CapZone

    for kind in (CapKind.EXPRESS, CapKind.COD):
        CapZone.objects.get_or_create(kind=kind, cap="50100")
    first = confirmed_c_express(owner, staff, stocked)
    second = confirmed_c_express(owner, staff, stocked)
    for order in (first, second):
        review.flag_review(order, "credit_capped")  # a flagged order cannot ship
    client.force_login(staff)
    response = client.post(
        reverse("portal:deliveries_out"), {"order[]": [first.number, second.number]}
    )
    shown = messages_of(client.get(response["Location"]))
    assert "0 done, 2 refused." in shown
    refusals = [m for m in shown if "refused." not in m]
    assert len(refusals) == 2
    assert any(first.number in m for m in refusals)
    assert any(second.number in m for m in refusals)
