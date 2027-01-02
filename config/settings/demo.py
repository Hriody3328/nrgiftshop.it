"""The public test site (demo.nrgiftshop.it, docs/ops/demo.md): the same hardening as the real shop,
its own database, an open checkout and PayPal sandbox money only.

The rules below keep the two apart in both directions: `prod` refuses sandbox PayPal keys, and this
file refuses live ones, the real addresses, another database and courier labels."""

from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

from .server import *  # noqa: F403
from .server import DATABASES, PAYPAL_MODE, PORTAL_URL, SITE_URL, env

DEMO_SITE = True
DEMO_DATABASE = "nrgift_demo"

for _name, _url in (("SITE_URL", SITE_URL), ("PORTAL_URL", PORTAL_URL)):
    if not (urlsplit(_url).hostname or "").startswith(("demo.", "demo-")):
        raise ImproperlyConfigured(f"{_name} of the demo site must start with demo. or demo-")
if DATABASES["default"].get("NAME") != DEMO_DATABASE:
    raise ImproperlyConfigured(f"The demo site only runs on the database {DEMO_DATABASE}.")
if PAYPAL_MODE.strip() not in ("", "sandbox"):
    raise ImproperlyConfigured("PAYPAL_MODE must be sandbox on the demo site.")
if any(
    env.str(key, default="").strip() for key in ("SENDCLOUD_PUBLIC_KEY", "SENDCLOUD_SECRET_KEY")
):
    raise ImproperlyConfigured(
        "No Sendcloud keys on the demo site: a label there costs real money."
    )

if env.str("TELEGRAM_BOT_TOKEN", default="").strip():
    raise ImproperlyConfigured("No Telegram bot on the demo site: it would answer for the shop.")

# No mail ever leaves the demo: its data holds copied addresses and anyone may type one at the
# checkout. Mails are written to the log of the container instead (docs/ops/demo.md).
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.console.EmailBackend"}}

# The checkout is open for testing without the go-live gate of the real shop (apps/orders/gate.py).
ORDERS_CHECKOUT_DEV_PREVIEW = True
STOREFRONT_CART_ENABLED = True
MFA_TOTP_ISSUER = "NR Gift Shop DEMO"
