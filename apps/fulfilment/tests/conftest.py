from typing import Any

import pytest
from django.utils import timezone

from apps.orders.models import Order
from apps.orders.services import lifecycle
from apps.orders.tests.conftest import (  # noqa: F401  (fixtures shared with the orders tests)
    category,
    customer,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
    variant2,
)
from apps.orders.tests.svc import make_customer, place, stock_up


@pytest.fixture
def stocked(owner, variant, shop_ready):  # noqa: F811
    # shop_ready: a transactional test (two threads) flushes the seeded ShopSettings row.
    stock_up(owner, variant, 40)
    return variant


@pytest.fixture
def make_confirmed(staff, stocked):  # noqa: F811
    """A confirmed pay-later order of the given delivery method (standard / express / pickup)."""

    def _make(delivery: str = "standard", **kw: Any) -> Order:
        from apps.shop.models import CapKind, CapZone

        CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
        CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")
        if delivery == "standard":
            # pay-later (C) is not offered for courier orders: a paid A order, confirmed by hand
            placed = place(
                (stocked, 1),
                option="A",
                delivery="standard",
                cap="50100",
                user=make_customer(),
                **kw,
            )
            Order.objects.filter(pk=placed.order.pk).update(
                status="confirmed", confirmed_at=timezone.now()
            )
            return Order.objects.get(pk=placed.order.pk)
        buyer = make_customer(verified=True)
        placed = place((stocked, 1), option="C", delivery=delivery, cap="50100", user=buyer, **kw)
        return lifecycle.confirm_c(placed.order, actor=staff)

    return _make
