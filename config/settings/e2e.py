"""Settings of the browser tests (tests/e2e): the dev settings on their own database.

The e2e server, its seed scripts and the CI e2e jobs all use this module, so a seed can never
write into a developer's own database (the page seed checks the name). PayPal is "configured"
with dummy values and the FAKE client: these tests never call PayPal (D0006 stays untouched,
the fake is refused outside the dev and test settings).

    DJANGO_SETTINGS_MODULE=config.settings.e2e python manage.py runserver 127.0.0.1:8010
"""

import os
from urllib.parse import urlsplit

from .dev import *  # noqa: F403
from .dev import ALLOWED_HOSTS, DATABASES

# One address, unless a run asks for the split (tests/e2e/test_two_hosts_ui.py).
PORTAL_URL = os.environ.get("E2E_PORTAL_URL", "").rstrip("/")

if PORTAL_URL:  # never depends on the developer's own .env
    ALLOWED_HOSTS = [*ALLOWED_HOSTS, urlsplit(PORTAL_URL).hostname or ""]

E2E_DB_NAME = "nrgift_e2e_run"
DATABASES["default"]["NAME"] = E2E_DB_NAME

PAYPAL_CLIENT = "integrations.paypal.fake.FakePayPalClient"
PAYPAL_FAKE_ALLOWED = True
PAYPAL_MODE = "sandbox"
PAYPAL_CLIENT_ID = "e2e-dummy-client-id"
PAYPAL_CLIENT_SECRET = "e2e-dummy-secret"  # noqa: S105
PAYPAL_MERCHANT_ID = "MERCHANT123"  # = integrations.paypal.fake.DEFAULT_MERCHANT_ID
PAYPAL_WEBHOOK_ID = "TESTWEBHOOK01"
