from urllib.parse import urlsplit

import sentry_sdk
from django.core.exceptions import ImproperlyConfigured

from config.logging_filters import SENTRY_DATA_COLLECTION, sentry_before_send

from .base import *  # noqa: F403
from .base import (
    ORDERS_CHECKOUT_DEV_PREVIEW,
    ORDERS_CHECKOUT_OPEN,
    PICKUP_PIN_KEY_DEFAULT,
    PORTAL_URL,
    SENTRY_DSN,
    SITE_URL,
    env,
)

DEBUG = False
IS_PRODUCTION = True  # dev-only tools (seed_demo_stock) refuse to run here

_REQUIRED = (
    "SECRET_KEY",
    "DATABASE_URL",
    "ALLOWED_HOSTS",
    "IP_HASH_SALT",
    "OWNER_ALERT_EMAIL",
    "SITE_URL",
)
_missing = [key for key in _REQUIRED if not env.str(key, default="").strip()]
if _missing:
    raise ImproperlyConfigured(f"Missing required environment variables: {', '.join(_missing)}")

if env.str("IP_HASH_SALT") == "dev-only-salt":
    raise ImproperlyConfigured("IP_HASH_SALT must not be the development default.")

if ORDERS_CHECKOUT_DEV_PREVIEW:
    raise ImproperlyConfigured("ORDERS_CHECKOUT_DEV_PREVIEW must be False in production.")

_pin_key = env.str("PICKUP_PIN_KEY", default="")
if _pin_key in ("", PICKUP_PIN_KEY_DEFAULT) or len(_pin_key) < 16:
    raise ImproperlyConfigured("PICKUP_PIN_KEY must be set to a secret of at least 16 characters.")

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

# Sendcloud: all four set (labels on) or all empty (off); never half-configured, never the fake.
_sendcloud = {
    key: env.str(key, default="").strip()
    for key in (
        "SENDCLOUD_PUBLIC_KEY",
        "SENDCLOUD_SECRET_KEY",
        "SENDCLOUD_SHIPPING_OPTION_CODE",
        "SENDCLOUD_SENDER_ADDRESS_ID",
    )
}
if any(_sendcloud.values()) and not all(_sendcloud.values()):
    raise ImproperlyConfigured(
        "The Sendcloud settings are partly set; missing: "
        + ", ".join(k for k, v in _sendcloud.items() if not v)
    )
_sender_id = _sendcloud["SENDCLOUD_SENDER_ADDRESS_ID"]  # same rule as integrations.sendcloud
if _sender_id and not (_sender_id.isascii() and _sender_id.isdigit() and int(_sender_id) > 0):
    raise ImproperlyConfigured("SENDCLOUD_SENDER_ADDRESS_ID must be a positive whole number.")
# A webhook secret of only spaces is no secret (it would count as unset and fall back to the API
# secret key silently): refuse it rather than guess.
_webhook_secret = env.str("SENDCLOUD_WEBHOOK_SECRET", default="")
if _webhook_secret and not _webhook_secret.strip():
    raise ImproperlyConfigured("SENDCLOUD_WEBHOOK_SECRET is only whitespace: set it or remove it.")
if SENDCLOUD_CLIENT.endswith("FakeSendcloudClient"):  # noqa: F405
    raise ImproperlyConfigured("The fake Sendcloud client is not allowed in production.")

if not SITE_URL.startswith("https://"):
    raise ImproperlyConfigured("SITE_URL must start with https:// in production.")

SECRET_KEY = env.str("SECRET_KEY")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS")
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["CONN_MAX_AGE"] = 60

# Behind Caddy (one trusted proxy): rate limits use the real client IP.
ALLAUTH_TRUSTED_PROXY_COUNT = env.int("ALLAUTH_TRUSTED_PROXY_COUNT", default=1)
if ALLAUTH_TRUSTED_PROXY_COUNT < 1:
    # Without a trusted proxy count every client IP is the proxy's: IP limits would be useless.
    raise ImproperlyConfigured("ALLAUTH_TRUSTED_PROXY_COUNT must be at least 1 in production.")

# Behind Caddy the request is plain HTTP: allauth builds the Google redirect URI with https.
ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"

# --- Security -----------------------------------------------------------
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_REDIRECT_EXEMPT = [r"^healthz/live$"]  # Docker healthcheck talks plain HTTP
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = False  # HTMX reads the token from the cookie/meta in plan-003/006
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[SITE_URL])

# --- Portal on its own address (plan-028, D0016) -------------------------
if PORTAL_URL:
    _portal, _shop = urlsplit(PORTAL_URL), urlsplit(SITE_URL)
    if f"https://{_portal.hostname}" != PORTAL_URL:
        raise ImproperlyConfigured("PORTAL_URL must be https://<host> and nothing more.")
    if _portal.hostname == _shop.hostname:
        raise ImproperlyConfigured("PORTAL_URL and SITE_URL must be two different hosts.")
    if not {_portal.hostname, _shop.hostname} <= set(ALLOWED_HOSTS) or any(
        h == "*" or h.startswith(".") for h in ALLOWED_HOSTS
    ):
        raise ImproperlyConfigured(
            "ALLOWED_HOSTS must name the hosts of SITE_URL and PORTAL_URL, without wildcards."
        )
    if env.list("CSRF_TRUSTED_ORIGINS", default=[]):
        # The two hosts are one "site" for browsers: a trusted origin would let one post to the
        # other. Forms on their own host need none.
        raise ImproperlyConfigured("Remove CSRF_TRUSTED_ORIGINS when PORTAL_URL is set.")
    CSRF_TRUSTED_ORIGINS = []
    # Host-only and https-only by the browser's own rule: one host cannot set it for the other.
    SESSION_COOKIE_NAME = "__Host-sessionid"

# --- Email: SMTP from env ----------------------------------------------
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": env.str("EMAIL_HOST", default="smtp.gmail.com"),
            "port": env.int("EMAIL_PORT", default=587),
            "username": env.str("EMAIL_HOST_USER", default=""),
            "password": env.str("EMAIL_HOST_PASSWORD", default=""),
            "use_tls": env.bool("EMAIL_USE_TLS", default=True),
            "timeout": 10,  # seconds; a stuck SMTP server must not hang the tick or the web
        },
    }
}

# --- Sentry (EU DSN from env; no PII) -----------------------------------
if SENTRY_DSN:
    sentry_sdk.init(
        dsn=SENTRY_DSN,
        data_collection=SENTRY_DATA_COLLECTION,  # sentry-sdk 3.x (no `send_default_pii`)
        before_send=sentry_before_send,
        max_request_body_size="never",
        traces_sample_rate=0.0,
        environment=env.str("SENTRY_ENVIRONMENT", default="production"),
    )
