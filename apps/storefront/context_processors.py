"""Shell data for every storefront template, exposed as `sf`.

Nothing is read until a template touches an attribute (cached properties), so portal and admin
pages pay zero queries for this processor.
"""

from decimal import Decimal
from functools import cached_property

from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone, translation

from apps.catalogue.public_selectors import NavTerms, Term, nav_terms
from apps.content.page_presenter import PageLinks, links_for
from apps.content.page_selectors import page_links
from apps.marketing.offer_selectors import ActiveOffer, active_offers
from apps.marketing.session import get_code
from apps.orders import gate
from apps.orders.cart.selectors import cart_count
from apps.payments.selectors import paypal_ready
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

    @cached_property
    def pages(self) -> PageLinks:
        """The content pages to link and the legal codes in force: ONE query, read only when
        a template or view asks."""
        return links_for(page_links(timezone.now()), translation.get_language())

    @property
    def cart_enabled(self) -> bool:
        return bool(settings.STOREFRONT_CART_ENABLED)

    @property
    def checkout_open(self) -> bool:
        return gate.checkout_open()

    @property
    def paypal_open(self) -> bool:
        """A customer can really pay with PayPal now (the footer names it only then)."""
        return gate.checkout_open() and paypal_ready()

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

    @cached_property
    def active_offers(self) -> tuple[ActiveOffer, ...]:
        """Active offers with something left to sell (A8): ONE query per request, read only when
        a template or view asks. The dot, the menu link, the shop filter, the strip, the banner
        and the hero all reuse it."""
        return active_offers()

    @property
    def offers_active(self) -> bool:
        return bool(self.active_offers)

    @property
    def offers_link(self) -> str:
        """The `?offer=` value of the menu link: the slug of the only offer, else "all"."""
        found = self.active_offers
        return found[0].slug if len(found) == 1 else "all"

    @property
    def first_offer(self) -> ActiveOffer | None:
        found = self.active_offers
        return found[0] if found else None


def shell_for(request: HttpRequest) -> StorefrontShell:
    """The one shell of this request (memoised on it), so a view and the templates it renders
    share the cached `active_offers`."""
    shell = getattr(request, "_storefront_shell", None)
    if shell is None:
        shell = StorefrontShell(request)
        request._storefront_shell = shell  # type: ignore[attr-defined]
    return shell


def storefront(request: HttpRequest) -> dict[str, StorefrontShell]:
    return {"sf": shell_for(request)}
