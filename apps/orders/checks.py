"""Django system checks of the orders app (V16, V28)."""

from typing import Any

from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.urls import NoReverseMatch, resolve, reverse

from . import gate, hooks


def _payments_installed() -> bool:
    return apps.is_installed("apps.payments")


@register(Tags.models)
def check_payment_hooks(app_configs: Any, **kwargs: Any) -> list[Error]:
    """With `apps.payments` installed, the in-flight and void handlers must exist: without
    them an order could be cancelled or expired under a payment that is being approved."""
    if _payments_installed() and not hooks.has_in_flight_handlers():
        return [
            Error(
                "apps.payments is installed but no has_payment_in_flight / void_open_attempts "
                "handler is registered.",
                id="orders.E001",
            )
        ]
    return []


# Named routes the order screens must provide (plan-008 section 2.9): (url name, reverse kwargs).
PORTAL_ROUTES: tuple[tuple[str, dict[str, str]], ...] = (
    ("portal:orders", {}),
    ("portal:order_detail", {"number": "NR-2000-000001"}),
    ("portal:order_act", {"number": "NR-2000-000001"}),
    ("portal:deliveries", {}),
    ("portal:counter_sale", {}),
)
_PORTAL_GAP = "the plan-008 order screens (not built yet)"


def _portal_gap() -> list[str]:
    """A gap while the portal or fulfilment app is missing, a named route does not reverse, or a
    route still resolves to the A0 stub view (`placeholder = True`). URL names are strings: no
    portal import (orders sits below portal)."""
    if not (apps.is_installed("apps.portal") and apps.is_installed("apps.fulfilment")):
        return [f"{_PORTAL_GAP}: apps.portal / apps.fulfilment are not installed"]
    stubs: list[str] = []
    for name, kwargs in PORTAL_ROUTES:
        try:
            func = resolve(reverse(name, kwargs=kwargs)).func
        except NoReverseMatch:
            return [f"{_PORTAL_GAP}: route {name} is missing"]
        if getattr(func, "placeholder", False):
            stubs.append(name)
    if stubs:
        return [f"{_PORTAL_GAP}: still a placeholder: {', '.join(stubs)}"]
    return []


def go_live_gaps() -> list[str]:
    """What is still missing before `ORDERS_CHECKOUT_OPEN` may be True (V28)."""
    gaps: list[str] = []
    if not _payments_installed():
        gaps.append("apps.payments is not installed")
    elif not hooks.has_in_flight_handlers():
        gaps.append("the payments in-flight / void handlers are not registered")
    if _payments_installed() and hooks.has_go_live_checks():
        gaps.extend(hooks.fire_go_live_checks())
    else:  # never shorter by uninstalling payments: its two checks are then simply missing
        gaps.append("no passing PayPal check (apps.payments checks are not registered)")
        gaps.append("the staff-money daily summary task is not registered")
    gaps.extend(_portal_gap())
    return gaps


@register(Tags.models)
def check_checkout_gate(app_configs: Any, **kwargs: Any) -> list[Error]:
    if not getattr(settings, "ORDERS_CHECKOUT_OPEN", False):
        return []
    return [
        Error(
            f"ORDERS_CHECKOUT_OPEN is True but: {gap}.",
            id="orders.E002",
        )
        for gap in go_live_gaps()
    ]


@register(Tags.models)
def check_cart_for_checkout(app_configs: Any, **kwargs: Any) -> list[Warning]:
    """A checkout that is open while nobody can fill a cart is almost certainly a mistake."""
    if gate.checkout_open() and not gate.cart_enabled():
        return [
            Warning(
                "The checkout is open but STOREFRONT_CART_ENABLED is False.",
                hint="Customers cannot add anything to a cart.",
                id="orders.W003",
            )
        ]
    return []
