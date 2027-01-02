"""Settings shared by every environment. Secrets and hosts come from the environment."""

from datetime import timedelta
from pathlib import Path

from django.utils.csp import CSP

from config.env import BASE_DIR, env

# --- Apps ---------------------------------------------------------------
INSTALLED_APPS = [
    # Custom admin config installs the owner-only admin site (apps.accounts.sites).
    "apps.accounts.admin_config.OwnerAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "allauth",
    "allauth.account",
    "allauth.mfa",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
    # Project apps. Layers: core, audit, accounts, shop, notify, catalogue, stock, orders, portal.
    "apps.core",
    "apps.audit",
    "apps.accounts",
    "apps.notify",
    "apps.shop",
    "apps.catalogue",
    "apps.stock",
    "apps.orders",
    "apps.payments",
    "apps.fulfilment",
    "apps.marketing",
    "apps.content",
    "apps.portal",
    "apps.storefront",
]

# Order is fixed by plan-001 "Approach".
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.robots.RobotsTagMiddleware",  # noindex on private paths (plan-015 C6)
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "apps.core.middleware.HtmxBoostMiddleware",  # boosted clicks render full pages (D0011)
    "apps.core.middleware.IdleAwareSessionMiddleware",  # polls do not extend the session
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "apps.accounts.host_middleware.HostGuardMiddleware",  # portal and shop apart (plan-028)
    "apps.accounts.middleware.PortalLanguageMiddleware",
    "apps.accounts.middleware.SessionPolicyMiddleware",
    "apps.accounts.middleware.CustomerAuthGuardMiddleware",
    "apps.marketing.middleware.CouponLinkMiddleware",
    "apps.portal.middleware.PageStateMiddleware",
    "apps.audit.middleware.AuditContextMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.storefront.context_processors.storefront",
                "apps.accounts.context_processors.auth_layout",
                "apps.core.context_processors.demo_site",
            ],
        },
    },
]

# --- i18n / time --------------------------------------------------------
TIME_ZONE = "Europe/Rome"
USE_TZ = True
USE_I18N = True
LANGUAGE_CODE = "it"
LANGUAGES = [("it", "Italiano"), ("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]

# --- Static / media -----------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = Path(env.str("MEDIA_ROOT", default=str(BASE_DIR / "media")))

STORAGES = {
    # Public media (product images): served by Caddy.
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(MEDIA_ROOT / "public"), "base_url": MEDIA_URL},
    },
    # Private media (labels, return photos, receipts): never served by the web server.
    "private": {
        "BACKEND": "config.storage.PrivateFileSystemStorage",
        "OPTIONS": {"location": str(MEDIA_ROOT / "private")},
    },
    # JS / CSS URLs carry ?v=<content digest>: Caddy caches /static/ as immutable (D0011).
    "staticfiles": {"BACKEND": "config.storage.VersionedStaticFilesStorage"},
}

# --- Cache: shared by all gunicorn workers (allauth rate limits) --------
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
        # allauth's login limits live here; keep them from being culled early (plan-005 V19).
        "OPTIONS": {"MAX_ENTRIES": 100000},
    }
}

# --- Auth ---------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "account_login"
LOGIN_REDIRECT_URL = "/portal/"
LOGOUT_REDIRECT_URL = "/"

# Staff / owner sessions expire after 12 h idle (customers: 7 days, set in plan-007).
SESSION_COOKIE_AGE = int(timedelta(hours=12).total_seconds())
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "apps.core.views.errors.form_too_old"

# allauth: sign in with the email or the (optional) username; no public signup (plan-007 opens it).
ACCOUNT_ADAPTER = "apps.accounts.adapters.ClosedAccountAdapter"
ACCOUNT_USER_MODEL_USERNAME_FIELD = "username"
ACCOUNT_LOGIN_METHODS = {"email", "username"}
ACCOUNT_FORMS = {
    "login": "apps.accounts.forms.LoginForm",
    "reset_password": "apps.accounts.forms.ResetPasswordForm",
}
ACCOUNT_PASSWORD_RESET_TOKEN_GENERATOR = "apps.accounts.tokens.ResetTokenGenerator"  # noqa: S105 (a class path)
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "none"  # internal users are created by the owner
ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False  # password reset sends no mail to unknown addresses
ACCOUNT_LOGOUT_REDIRECT_URL = "/"
ACCOUNT_REAUTHENTICATION_TIMEOUT = 300  # money and user pages ask for the password every 5 min
ACCOUNT_REAUTHENTICATION_METHODS = ("password", "mfa")
ACCOUNT_RATE_LIMITS = {
    "login": "30/m/ip",
    "login_failed": "10/m/ip,5/5m/key",
    "reset_password": "20/m/ip,1/m/key",  # one reset mail per minute per address
}
ACCOUNT_USER_DISPLAY = "apps.accounts.adapters.user_display"  # no "user#12" in the login message

# --- Customer accounts (plan-007) ---------------------------------------
# Google sign-in is for customers only. The APP entry exists only when both keys are set; without
# it allauth cannot find the app (500), so config/urls.py answers 404 for /accounts/google/.
GOOGLE_OAUTH_CLIENT_ID = env.str("GOOGLE_OAUTH_CLIENT_ID", default="").strip()
GOOGLE_OAUTH_CLIENT_SECRET = env.str("GOOGLE_OAUTH_CLIENT_SECRET", default="").strip()
GOOGLE_OAUTH_CONFIGURED = bool(GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET)
_google: dict[str, object] = {
    "SCOPE": ["profile", "email"],
    "AUTH_PARAMS": {"access_type": "online"},
    "OAUTH_PKCE_ENABLED": True,
}
if GOOGLE_OAUTH_CONFIGURED:
    _google["APP"] = {
        "client_id": GOOGLE_OAUTH_CLIENT_ID,
        "secret": GOOGLE_OAUTH_CLIENT_SECRET,
        "key": "",
    }
SOCIALACCOUNT_PROVIDERS = {"google": _google}
SOCIALACCOUNT_STORE_TOKENS = False
SOCIALACCOUNT_LOGIN_ON_GET = False  # login starts by POST (CSRF)
SOCIALACCOUNT_EMAIL_AUTHENTICATION = False  # we connect explicitly, customers only (social.py)
SOCIALACCOUNT_ADAPTER = "apps.accounts.social.CustomerSocialAdapter"
CUSTOMER_ACCOUNTS_ENABLED = env.bool("CUSTOMER_ACCOUNTS_ENABLED", default=False)
CUSTOMER_SIGNUP_OPEN = env.bool("CUSTOMER_SIGNUP_OPEN", default=True)
CUSTOMER_SESSION_AGE = int(timedelta(days=7).total_seconds())  # idle; staff keep 12 h
CUSTOMER_REAUTH_SECONDS = 300
CUSTOMER_HOME_URL_NAME = "storefront:account"

# Number of reverse proxies we control (Caddy = 1 in prod). 0 = ignore X-Forwarded-For.
ALLAUTH_TRUSTED_PROXY_COUNT = env.int("ALLAUTH_TRUSTED_PROXY_COUNT", default=0)
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
MFA_TOTP_ISSUER = "NR Gift Shop"

# --- App settings read by later plans ----------------------------------
# The public test site (config/settings/demo.py, docs/ops/demo.md): a notice on every page, no
# search engines, sandbox money only.
DEMO_SITE = False
SITE_URL = env.str("SITE_URL", default="http://localhost:8000")
# The staff portal's own address, e.g. https://portal.nrgiftshop.it (plan-028). Empty = portal and
# shop share SITE_URL.
PORTAL_URL = env.str("PORTAL_URL", default="").strip().rstrip("/")
ADMIN_URL = env.str("ADMIN_URL", default="nr-control/").strip("/") + "/"
IP_HASH_SALT = env.str("IP_HASH_SALT", default="dev-only-salt")
TELEGRAM_BOT_TOKEN = env.str("TELEGRAM_BOT_TOKEN", default="")
TELEGRAM_BOT_USERNAME = env.str("TELEGRAM_BOT_USERNAME", default="")
OWNER_ALERT_EMAIL = env.str("OWNER_ALERT_EMAIL", default="")
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="NR Gift Shop <no-reply@localhost>")
SENTRY_DSN = env.str("SENTRY_DSN", default="")

# --- Content Security Policy (Django 6 built-in): no inline / eval scripts
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "font-src": [CSP.SELF],
    "connect-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

# --- Logging: console only; log user ids, never emails ------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact_email": {"()": "config.logging_filters.EmailRedactFilter"}},
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "plain",
            "filters": ["redact_email"],
        }
    },
    "root": {"handlers": ["console"], "level": env.str("LOG_LEVEL", default="INFO")},
    # The PDF engine is chatty at lower levels (CSS it skips, font subsetting).
    "loggers": {"weasyprint": {"level": "ERROR"}, "fontTools": {"level": "ERROR"}},
}

# Email uniqueness is a UniqueConstraint(Lower("email")), not unique=True on the field.
SILENCED_SYSTEM_CHECKS = ["auth.W004"]

# --- Notifications, tick, uploads (plan-001 WP7-WP9) -------------------
# Client factories: swapped for fakes in tests (integrations/*/__init__.py).
MAIL_CLIENT = "integrations.mail.client.DjangoMailClient"
TELEGRAM_CLIENT = "integrations.telegram.client.TelegramBotClient"
PAYPAL_CLIENT = "integrations.paypal.client.HttpPayPalClient"
# Only the test settings turn this on: the system check refuses the fake client otherwise (S13).
PAYPAL_FAKE_ALLOWED = False
PAYPAL_MODE = env.str("PAYPAL_MODE", default="")  # "sandbox" | "live"
PAYPAL_CLIENT_ID = env.str("PAYPAL_CLIENT_ID", default="")
PAYPAL_CLIENT_SECRET = env.str("PAYPAL_CLIENT_SECRET", default="")
PAYPAL_MERCHANT_ID = env.str("PAYPAL_MERCHANT_ID", default="")
PAYPAL_WEBHOOK_ID = env.str("PAYPAL_WEBHOOK_ID", default="")
# Report PDFs (plan-025); the fake is for the test settings only (check core.E001).
PDF_RENDERER = "integrations.pdf.weasy.WeasyPdfRenderer"
PDF_FAKE_ALLOWED = False
# Sendcloud (plan-008 B2). All four of public key, secret key, shipping option code and sender
# address id set = labels on; all empty = Sendcloud off (manual tracking only); partly set = error.
SENDCLOUD_CLIENT = "integrations.sendcloud.client.HttpSendcloudClient"
SENDCLOUD_FAKE_ALLOWED = False  # only the test settings turn this on (check fulfilment.E002)
SENDCLOUD_PUBLIC_KEY = env.str("SENDCLOUD_PUBLIC_KEY", default="")
SENDCLOUD_SECRET_KEY = env.str("SENDCLOUD_SECRET_KEY", default="")
SENDCLOUD_SHIPPING_OPTION_CODE = env.str(
    "SENDCLOUD_SHIPPING_OPTION_CODE", default=""
)  # brt:standard
SENDCLOUD_SENDER_ADDRESS_ID = env.str("SENDCLOUD_SENDER_ADDRESS_ID", default="")
SENDCLOUD_WEBHOOK_SECRET = env.str("SENDCLOUD_WEBHOOK_SECRET", default="")  # default: secret key
OUTBOX_MAX_ATTEMPTS = 5
OUTBOX_BATCH_SIZE = 20
OUTBOX_STALE_CLAIM_MINUTES = 15  # a row stuck in "sending" this long is retried
TELEGRAM_LINK_TTL_MINUTES = 10
TICK_LOCK_ID = 0x4E520001  # pg advisory lock key shared by every shop_tick run
JOBRUN_KEEP_DAYS = 14
UPLOAD_MAX_BYTES = 5 * 1024 * 1024

# --- Catalogue images (plan-002) ----------------------------------------
PRODUCT_IMAGE_MAX_BYTES = 12 * 1024 * 1024
IMAGE_MAX_PIXELS = 40_000_000
PRODUCT_IMAGES_MAX = 6
IMAGE_FETCH_CLIENT = "integrations.imagefetch.client.RequestsImageFetcher"
IMAGE_FETCH_ALLOWED_HOSTS = ["images.unsplash.com"]

# Stock & purchases (plan-004).
STOCK_PURCHASE_EDIT_HOURS = 24
STOCK_RATE_JUMP_PCT = 10
STOCK_DIGEST_HOUR = 8
STOCK_DIGEST_MAX_LINES = 30
STOCK_PURCHASE_MAX_LINES = 100
STOCK_PURCHASE_MAX_AGE_DAYS = 365

# Orders (plan-005). The checkout stays closed until payments and the order screens exist (V28).
ORDERS_CHECKOUT_OPEN = False
# Try the checkout without opening it: needs DEBUG or DEMO_SITE (prod.py refuses it).
ORDERS_CHECKOUT_DEV_PREVIEW = False
# Version stamp stored as terms_version / privacy_version on every order until plan-009.
LEGAL_VERSION = "legal-2026-12-v0"
# Key of the derived pickup PIN (V21). Production must set its own (see prod.py).
PICKUP_PIN_KEY_DEFAULT = "dev-only-pickup-pin-key"
PICKUP_PIN_KEY = env.str("PICKUP_PIN_KEY", default=PICKUP_PIN_KEY_DEFAULT)
PICKUP_PIN_MAX_FAILURES = 5
ORDER_TOKEN_DAYS_AFTER_FINAL = 30
ORDER_GRANT_HOURS = 24

# Storefront (plan-003). The cart (plan-005 Build B) stays hidden until go-live; dev.py turns it on.
STOREFRONT_CART_ENABLED = False
CONTACT_PRIVACY_VERSION = "contact-2026-12-v0"
CONTACT_RETENTION_DAYS = 730
