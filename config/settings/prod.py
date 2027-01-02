"""The real shop. The server hardening is in `server.py`; here are the rules about real money."""

from django.core.exceptions import ImproperlyConfigured

from .server import *  # noqa: F403
from .server import ORDERS_CHECKOUT_DEV_PREVIEW, ORDERS_CHECKOUT_OPEN, env

if ORDERS_CHECKOUT_DEV_PREVIEW:
    raise ImproperlyConfigured("ORDERS_CHECKOUT_DEV_PREVIEW must be False in production.")

if ORDERS_CHECKOUT_OPEN:
    _paypal_missing = [
        key
        for key in (
            "PAYPAL_MODE",
            "PAYPAL_CLIENT_ID",
            "PAYPAL_CLIENT_SECRET",
            "PAYPAL_MERCHANT_ID",
            "PAYPAL_WEBHOOK_ID",
        )
        if not env.str(key, default="").strip()
    ]
    if _paypal_missing:
        raise ImproperlyConfigured(
            f"ORDERS_CHECKOUT_OPEN needs these PayPal settings: {', '.join(_paypal_missing)}"
        )
    if env.str("PAYPAL_MODE", default="").strip() != "live":
        raise ImproperlyConfigured("ORDERS_CHECKOUT_OPEN needs PAYPAL_MODE=live in production.")

# Never sandbox keys in production, even with checkout closed: the pay page, the QR collect screen
# and the attempt endpoints still serve existing orders, and a free sandbox buyer account would
# "pay" a real balance. Sandbox runs on a dev machine (docs/ops/paypal.md sections 3-4).
_paypal_mode = env.str("PAYPAL_MODE", default="").strip()
if _paypal_mode and _paypal_mode != "live":
    raise ImproperlyConfigured("PAYPAL_MODE must be live in production (sandbox is for dev only).")
