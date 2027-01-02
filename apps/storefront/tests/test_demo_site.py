"""The public test site (config/settings/demo.py): open for testing, and never mixed up with the
real shop (docs/ops/demo.md)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.test import override_settings

from apps.orders import gate

ROOT = Path(__file__).resolve().parents[3]
ENV = {
    "DJANGO_READ_DOTENV": "0",
    "SECRET_KEY": "k" * 60,
    "DATABASE_URL": "postgres://u:p@localhost/nrgift_demo",
    "ALLOWED_HOSTS": "demo.example.it,demo-portal.example.it",
    "SITE_URL": "https://demo.example.it",
    "PORTAL_URL": "https://demo-portal.example.it",
    "IP_HASH_SALT": "demo-salt-0123456789",
    "OWNER_ALERT_EMAIL": "owner@example.it",
    "PICKUP_PIN_KEY": "pin-key-0123456789-abcdef",
    "PAYPAL_MODE": "sandbox",
}
SHOW = (
    "; print(s.DEMO_SITE, s.DEBUG, s.ORDERS_CHECKOUT_OPEN, s.SECURE_SSL_REDIRECT,"
    " 'console' in str(s.MAILERS))"
)


def _load(name: str, **extra: str) -> subprocess.CompletedProcess[str]:
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("PAYPAL_", "SENDCLOUD_"))}
    code = f"import sys; sys.path.insert(0, sys.argv[1]); import config.settings.{name} as s{SHOW}"
    return subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code, str(ROOT)],
        env={**kept, **ENV, **extra},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_demo_settings_load_with_the_server_hardening():
    done = _load("demo")
    assert done.returncode == 0, done.stderr[-400:]
    assert done.stdout.split() == ["True", "False", "False", "True", "True"]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"PAYPAL_MODE": "live"}, "PAYPAL_MODE must be sandbox"),
        ({"SITE_URL": "https://example.it", "ALLOWED_HOSTS": "example.it,demo-portal.example.it"},
         "SITE_URL of the demo site"),
        ({"PORTAL_URL": ""}, "PORTAL_URL of the demo site"),
        ({"DATABASE_URL": "postgres://u:p@localhost/nrgift"}, "only runs on the database"),
        ({"SENDCLOUD_PUBLIC_KEY": "a", "SENDCLOUD_SECRET_KEY": "b",
          "SENDCLOUD_SHIPPING_OPTION_CODE": "brt:standard", "SENDCLOUD_SENDER_ADDRESS_ID": "5"},
         "No Sendcloud keys"),
        ({"TELEGRAM_BOT_TOKEN": "1:x"}, "No Telegram bot"),
        ({"PICKUP_PIN_KEY": ""}, "PICKUP_PIN_KEY"),  # a rule shared with the real shop
    ],
)  # fmt: skip
def test_demo_refuses_what_belongs_to_the_real_shop(extra, message):
    done = _load("demo", **extra)
    assert done.returncode != 0
    assert "ImproperlyConfigured" in done.stderr and message in done.stderr


def test_the_real_shop_still_refuses_sandbox_money():
    done = _load("prod")
    assert done.returncode != 0 and "PAYPAL_MODE must be live" in done.stderr
    assert _load("prod", PAYPAL_MODE="").stdout.split()[0] == "False"


@pytest.mark.parametrize(
    ("demo", "preview", "is_open"), [(True, True, True), (True, False, False), (False, True, False)]
)
def test_checkout_gate(demo, preview, is_open):
    with override_settings(
        DEBUG=False,
        DEMO_SITE=demo,
        ORDERS_CHECKOUT_DEV_PREVIEW=preview,
        ORDERS_CHECKOUT_OPEN=False,
    ):
        assert gate.checkout_open() is is_open


@pytest.mark.django_db
def test_the_notice_and_noindex_are_on_the_demo_only(client):
    assert settings.DEMO_SITE is False
    for path in ("/it/", "/accounts/login/"):
        page = client.get(path)
        assert b"demo-bar" not in page.content and b"shared/demo.css" not in page.content
    assert "X-Robots-Tag" not in client.get("/it/")
    with override_settings(DEMO_SITE=True):
        for path in ("/it/", "/accounts/login/"):
            page = client.get(path)
            assert b'class="demo-bar"' in page.content and b"shared/demo.css" in page.content
            assert page["X-Robots-Tag"] == "noindex, nofollow"


def test_the_demo_compose_file_never_takes_the_real_names():
    text = (ROOT / "docker/compose.demo.yml").read_text("utf-8")
    body = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    assert "nrgift-app" not in body and "nr-gift-shop-web:" not in body
    assert "name: nr-gift-shop-demo" in body and "config.settings.demo" in body
