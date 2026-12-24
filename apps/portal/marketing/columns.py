"""The "Offer price" column of the products table (plan-010 F10), registered from
`PortalConfig.ready()`. Shown to every role, like the Price column (the shop shows it anyway)."""

from collections.abc import Sequence

from django.utils.translation import gettext_lazy as _

from apps.catalogue.models import Product
from apps.marketing import offer_selectors
from apps.portal.catalogue import tables


def best_offer_prices(products: Sequence[Product]) -> dict[int, offer_selectors.OfferPrice]:
    """Product id -> the lowest running offer price over its variants. ONE `offer_prices` call for
    the whole page (the variants are prefetched by the product list), never one per row."""
    owner_of: dict[int, int] = {}
    for product in products:
        for variant in product.variants.all():
            if not variant.active or variant.price is None:
                continue  # the shop cannot sell it, so no offer price is shown for it
            owner_of[variant.pk] = product.pk
    best: dict[int, offer_selectors.OfferPrice] = {}
    for variant_id, price in offer_selectors.offer_prices(owner_of).items():
        product_id = owner_of[variant_id]
        if product_id not in best or price.price < best[product_id].price:
            best[product_id] = price
    return best


def register() -> None:
    tables.register_column(
        tables.Column(
            "offer",
            _("Offer price"),
            "portal/products/cells/offer.html",
            prefetch=best_offer_prices,
        )
    )
