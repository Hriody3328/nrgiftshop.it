"""The two go-live switches of the storefront (build-b.md §1). Read at call time so tests can
use `override_settings`."""

from django.conf import settings


def cart_enabled() -> bool:
    """Add buttons, drawer, header icon and `/cart/*` endpoints."""
    return bool(getattr(settings, "STOREFRONT_CART_ENABLED", False))


def checkout_open() -> bool:
    """The checkout form, the quote endpoint and the placing POST. The preview works only
    with DEBUG or on the demo site (production refuses to start with it on)."""
    if getattr(settings, "ORDERS_CHECKOUT_OPEN", False):
        return True
    test_site = settings.DEBUG or settings.DEMO_SITE
    return bool(test_site and getattr(settings, "ORDERS_CHECKOUT_DEV_PREVIEW", False))
