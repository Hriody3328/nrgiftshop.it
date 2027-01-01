import os

from .base import *  # noqa: F403
from .base import env

DEBUG = False
SECRET_KEY = "test-secret-key-not-for-production"  # noqa: S105
ALLOWED_HOSTS = ["testserver", "localhost"]
PORTAL_URL = ""  # one address; tests/hosts switches the split on (never a developer's .env)
DATABASES = {
    "default": env.db("DATABASE_URL", default="postgres://nrgift:nrgift@localhost:5432/nrgift_dev")
}
# Parallel local runs (several agents at once) each set their own TEST_DB_NAME, so they do not
# drop each other's test database. Unset: Django's default "test_<name>".
if _test_db_name := os.environ.get("TEST_DB_NAME", ""):  # local test knob, not a deploy setting
    DATABASES["default"]["TEST"] = {"NAME": _test_db_name}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
MAIL_CLIENT = "integrations.mail.fake.FakeMailClient"
PDF_RENDERER = "integrations.pdf.fake.FakePdfRenderer"
PDF_FAKE_ALLOWED = True
TELEGRAM_CLIENT = "integrations.telegram.fake.FakeTelegramClient"
OWNER_ALERT_EMAIL = "owner-alerts@example.test"
TELEGRAM_BOT_USERNAME = "nr_test_bot"
PAYPAL_CLIENT = "integrations.paypal.fake.FakePayPalClient"
PAYPAL_FAKE_ALLOWED = True
PAYPAL_MODE = "sandbox"
PAYPAL_CLIENT_ID = "test-client-id"
PAYPAL_CLIENT_SECRET = "test-client-secret"  # noqa: S105
PAYPAL_MERCHANT_ID = "MERCHANT123"  # = integrations.paypal.fake.DEFAULT_MERCHANT_ID
PAYPAL_WEBHOOK_ID = "TESTWEBHOOK01"
SENDCLOUD_CLIENT = "integrations.sendcloud.fake.FakeSendcloudClient"
SENDCLOUD_FAKE_ALLOWED = True
SENDCLOUD_PUBLIC_KEY = "test-sc-public"
SENDCLOUD_SECRET_KEY = "test-sc-secret"  # noqa: S105
SENDCLOUD_SHIPPING_OPTION_CODE = "brt:standard"
SENDCLOUD_SENDER_ADDRESS_ID = "55"

# Customer accounts on; fake Google keys so the provider exists (no network call is made).
CUSTOMER_ACCOUNTS_ENABLED = True
GOOGLE_OAUTH_CLIENT_ID = "test-google-client-id.apps.googleusercontent.com"
GOOGLE_OAUTH_CLIENT_SECRET = "test-google-client-secret"  # noqa: S105
GOOGLE_OAUTH_CONFIGURED = True
SOCIALACCOUNT_PROVIDERS = {
    "google": {
        **SOCIALACCOUNT_PROVIDERS["google"],  # noqa: F405
        "APP": {
            "client_id": GOOGLE_OAUTH_CLIENT_ID,
            "secret": GOOGLE_OAUTH_CLIENT_SECRET,
            "key": "",
        },
    }
}
