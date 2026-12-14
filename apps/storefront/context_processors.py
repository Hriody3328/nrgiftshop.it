"""Shell data for every storefront template, exposed as `sf`.

Nothing is read until a template touches an attribute (cached properties), so portal and admin
pages pay zero queries for this processor.
"""

from decimal import Decimal
from functools import cached_property

from django.conf import settings
from django.http import HttpRequest

from apps.catalogue.public_selectors import NavTerms, Term, nav_terms
from apps.shop.models import ShopSettings
from apps.shop.selectors import get_settings


class StorefrontShell:
    """Lazy bag for the header, mobile menu and footer."""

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
    def account_enabled(self) -> bool:
        return False  # plan-007

    @property
    def offers_active(self) -> bool:
        return False  # plan-010


def storefront(request: HttpRequest) -> dict[str, StorefrontShell]:
    return {"sf": StorefrontShell()}
