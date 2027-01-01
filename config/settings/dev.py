from urllib.parse import urlsplit

from .base import *  # noqa: F403
from .base import env

DEBUG = True
# Demo offer card beside the home hero until plan-010 brings real offers (needs DEBUG too).
STOREFRONT_DEMO_OFFER = True
# Cart and a checkout preview for local work (the checkout is still closed for real: DEBUG only).
STOREFRONT_CART_ENABLED = True
ORDERS_CHECKOUT_DEV_PREVIEW = True
# Customer accounts on for local work (the shop login also works without Google keys).
CUSTOMER_ACCOUNTS_ENABLED = True
SECRET_KEY = env.str("SECRET_KEY", default="dev-insecure-key-change-me")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
# Two sites on this PC as in production (plan-028): the shop on http://localhost:8000, the portal on
# http://portal.localhost:8000 (browsers resolve *.localhost by themselves). `PORTAL_URL=` in .env
# puts both on one address again, e.g. to open the portal from a phone on the LAN.
PORTAL_URL = env.str("PORTAL_URL", default="http://portal.localhost:8000").strip().rstrip("/")
if PORTAL_URL:
    ALLOWED_HOSTS = [*ALLOWED_HOSTS, urlsplit(PORTAL_URL).hostname or ""]
DATABASES = {
    "default": env.db("DATABASE_URL", default="postgres://nrgift:nrgift@localhost:5432/nrgift_dev")
}

# Console by default; set EMAIL_HOST (e.g. a mail catcher on port 1025) to send there.
_email_host = env.str("EMAIL_HOST", default="")
if _email_host:
    MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {
                "host": _email_host,
                "port": env.int("EMAIL_PORT", default=1025),
                "timeout": 10,
            },
        }
    }
else:
    MAILERS = {"default": {"BACKEND": "django.core.mail.backends.console.EmailBackend"}}
