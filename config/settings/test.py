from .base import *  # noqa: F403
from .base import env

DEBUG = False
SECRET_KEY = "test-secret-key-not-for-production"  # noqa: S105
ALLOWED_HOSTS = ["testserver", "localhost"]
DATABASES = {
    "default": env.db("DATABASE_URL", default="postgres://nrgift:nrgift@localhost:5432/nrgift_dev")
}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
MAIL_CLIENT = "integrations.mail.fake.FakeMailClient"
TELEGRAM_CLIENT = "integrations.telegram.fake.FakeTelegramClient"
OWNER_ALERT_EMAIL = "owner-alerts@example.test"
TELEGRAM_BOT_USERNAME = "nr_test_bot"
