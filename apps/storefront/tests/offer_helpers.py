"""Builders for the storefront offer tests (plan-010 OF-C): live products and real offers."""

from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import translation

from apps.catalogue.models import Category, Variant
from apps.marketing.models import Offer
from apps.marketing.services.offers import LineInput
from apps.marketing.tests.offer_helpers import make_offer
from apps.storefront.tests.test_product_selectors import V, build_product

D = Decimal


def live(cat: Category, slug: str, price: str = "25.00", qty: int = 10, **fields: Any) -> Variant:
    """A public one-variant product with stock; returns its variant."""
    built = build_product(cat, slug, variants=[V(price=price, qty=qty)], **fields)
    return next(iter(built.variants.values()))


def line(variant: Variant, qty: int = 5, type: str = "pct", value: str = "20") -> LineInput:
    return LineInput(variant.pk, type, D(value), qty)


def offer_of(owner: Any, *lines: LineInput, **over: Any) -> Offer:
    return make_offer(owner, *lines, **over)


def product_url(slug: str, lang: str = "it") -> str:
    with translation.override(lang):
        return reverse("storefront:product", kwargs={"slug": slug})
