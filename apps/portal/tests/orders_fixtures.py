"""Shared fixtures of the order-screen portal tests (plan-008 A3). Import with
`from .orders_fixtures import *  # noqa`. Real placement and real services build the orders; the
helpers return ready-made states (a new C order, an express one with a balance, ...)."""

# ruff: noqa: F401, F811  (fixtures are imported, then used as test arguments)

import time
from decimal import Decimal

import pytest
from django.test import Client

from apps.orders.models import Order
from apps.orders.services import lifecycle
from apps.orders.tests.conftest import (
    category,
    make_product,
    shop_ready,
    variant,
    variant2,
)
from apps.orders.tests.svc import (
    confirmed_c,
    confirmed_c_express,
    make_customer,
    place,
    stock_up,
)

from .stock_fixtures import (
    customer,
    customer_client,
    owner,
    owner_client,
    staff,
    staff2,
    staff2_client,
    staff_client,
)

D = Decimal
PASSWORD = "pw-Str0ng!pass"


@pytest.fixture(autouse=True)
def ready_shop(shop_ready):
    """Every test of this package needs the shop settings and the shipping methods."""


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 40)
    return variant


def reauth(client: Client) -> None:
    """Mark the session as freshly re-authenticated (allauth, 300 s)."""
    session = client.session
    session["account_authentication_methods_user"] = session["_auth_user_id"]
    session["account_authentication_methods"] = [
        {"method": "password", "at": time.time(), "reauthenticated": True}
    ]
    session.save()


def stale(client: Client) -> None:
    """The session was re-authenticated long ago (needs the password again)."""
    session = client.session
    session["account_authentication_methods_user"] = session["_auth_user_id"]
    session["account_authentication_methods"] = [
        {"method": "password", "at": time.time() - 4000, "reauthenticated": True}
    ]
    session.save()


def new_c(stocked, qty: int = 2, delivery: str = "pickup") -> Order:
    """A New pay-later order (needs a Verified account to be placed)."""
    if delivery == "express":
        from apps.shop.models import CapKind, CapZone

        CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
        CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")
    buyer = make_customer(verified=True)
    return place((stocked, qty), option="C", delivery=delivery, user=buyer, cap="50100").order


def messages_of(response) -> list[str]:
    return [str(m) for m in response.context["messages"]]


def follow_messages(client: Client, response) -> list[str]:
    """The messages shown on the page a 303 points to."""
    page = client.get(response["Location"])
    return messages_of(page)


def url_of(name: str, order: Order | None = None, **kwargs) -> str:
    from django.urls import reverse

    if order is not None:
        kwargs["number"] = order.number
    return reverse(f"portal:{name}", kwargs=kwargs)


@pytest.fixture
def make_confirmed(staff, stocked):
    """A Confirmed order of the given delivery method (standard / express / pickup)."""
    from django.utils import timezone

    def _make(delivery: str = "standard", **kw) -> Order:
        from apps.shop.models import CapKind, CapZone

        CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
        CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")
        if delivery == "standard":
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
