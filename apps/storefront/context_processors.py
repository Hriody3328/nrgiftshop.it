"""Shell data for every storefront template, exposed as `sf`.

Nothing is read until a template touches an attribute (cached properties), so portal and admin
pages pay zero queries for this processor.
"""

from decimal import Decimal
from functools import cached_property

from django.conf import settings
from django.http import HttpRequest

from apps.catalogue.public_selectors import NavTerms, Term, nav_terms
from apps.marketing.session import get_code
from apps.orders import gate
from apps.orders.cart.selectors import cart_count
from apps.shop.models import ShopSettings
from apps.shop.selectors import get_settings


class StorefrontShell:
    """Lazy bag for the header, mobile menu and footer."""

    def __init__(self, request: HttpRequest | None = None) -> None:
        self._request = request

    @cached_property
    def shop(self) -> ShopSettings:
        return get_settings()

    @cached_property
    def nav(self) -> NavTerms:
        return nav_terms()

    @property
    def categories(self) -> list[Term]:
        return self.nav.categories

    @property
    def occasions(self) -> list[Term]:
        return self.nav.occasions

    @cached_property
    def free_shipping_threshold(self) -> Decimal | None:
        return self.shop.free_shipping_threshold

    @cached_property
    def phone_href(self) -> str:
        return "".join(ch for ch in self.shop.phone if ch.isdigit() or ch == "+")

    @cached_property
    def whatsapp_digits(self) -> str:
        return "".join(ch for ch in self.shop.whatsapp if ch.isdigit())

    @cached_property
    def address_lines(self) -> list[str]:
        s = self.shop
        city = " ".join(p for p in (s.address_cap, s.address_city) if p)
        if city and s.address_province:
            city = f"{city} ({s.address_province})"
        return [line for line in (s.address_street, city) if line]

    @property
    def cart_enabled(self) -> bool:
        return bool(settings.STOREFRONT_CART_ENABLED)

    @property
    def checkout_open(self) -> bool:
        return gate.checkout_open()

    @cached_property
    def cart_count(self) -> int:
        """Units in the cart. No query for an anonymous visitor whose session has no cart."""
        return cart_count(self._request) if self._request is not None else 0

    @property
    def coupon_code(self) -> str:
        """The code saved from a `?coupon=` link or typed in the cart ("" when none). Shown by
        the banner only: no database check here, so the banner cannot reveal which codes exist."""
        return get_code(self._request) if self._request is not None else ""

    @property
    def account_enabled(self) -> bool:
        return bool(settings.CUSTOMER_ACCOUNTS_ENABLED)

    @property
    def offers_active(self) -> bool:
        return False  # plan-010


def storefront(request: HttpRequest) -> dict[str, StorefrontShell]:
    return {"sf": StorefrontShell(request)}
