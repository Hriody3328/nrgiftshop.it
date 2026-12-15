import sentry_sdk
from django.core.exceptions import ImproperlyConfigured

from config.logging_filters import sentry_before_send

from .base import *  # noqa: F403
from .base import ORDERS_CHECKOUT_DEV_PREVIEW, PICKUP_PIN_KEY_DEFAULT, SENTRY_DSN, SITE_URL, env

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
        send_default_pii=False,
        before_send=sentry_before_send,
        max_request_body_size="never",
        traces_sample_rate=0.0,
        environment=env.str("SENTRY_ENVIRONMENT", default="production"),
    )
