"""T55: system checks fulfilment.E001 / E002 / W001, and the privacy go-live gap closing."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.test import override_settings

from apps.fulfilment import checks
from apps.shop.models import ShippingMethod

NONE = {
    "SENDCLOUD_PUBLIC_KEY": "",
    "SENDCLOUD_SECRET_KEY": "",
    "SENDCLOUD_SHIPPING_OPTION_CODE": "",
    "SENDCLOUD_SENDER_ADDRESS_ID": "",
}


def ids() -> list[str]:
    return [m.id for m in checks.check_sendcloud_settings(None)]


@pytest.mark.django_db
def test_test_settings_are_clean():
    assert ids() == []


@pytest.mark.django_db
@pytest.mark.parametrize("name", list(NONE))
def test_e001_when_a_key_is_missing(name):
    with override_settings(**{name: ""}):
        assert "fulfilment.E001" in ids()


@pytest.mark.django_db
def test_all_empty_is_off_not_an_error():
    with override_settings(**NONE):
        assert "fulfilment.E001" not in ids()


@pytest.mark.django_db
def test_e002_fake_client_outside_test_settings():
    with override_settings(SENDCLOUD_FAKE_ALLOWED=False):
        assert "fulfilment.E002" in ids()


@pytest.mark.django_db
def test_w001_standard_on_sendcloud_without_keys():
    ShippingMethod.objects.filter(code="standard").update(carrier="sendcloud", active=True)
    assert "fulfilment.W001" not in ids()
    with override_settings(**NONE):
        assert "fulfilment.W001" in ids()
        ShippingMethod.objects.filter(code="standard").update(active=False)
        assert "fulfilment.W001" not in ids()
        ShippingMethod.objects.filter(code="standard").update(active=True, carrier="none")
        assert "fulfilment.W001" not in ids()


def test_the_privacy_gap_is_closed_by_the_registered_section():
    assert checks.go_live_gaps() == []


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["abc", "0", "-3", "1.5", "12 3"])
def test_e001_when_the_sender_address_id_is_not_a_positive_integer(bad):
    with override_settings(SENDCLOUD_SENDER_ADDRESS_ID=bad):
        assert "fulfilment.E001" in ids()


@pytest.mark.django_db
def test_a_positive_sender_address_id_passes():
    with override_settings(SENDCLOUD_SENDER_ADDRESS_ID=" 55 "):
        assert "fulfilment.E001" not in ids()


def test_the_webhook_secret_is_stripped_and_blank_counts_as_unset():
    from integrations.sendcloud import webhook_secret

    with override_settings(SENDCLOUD_WEBHOOK_SECRET="  own  "):
        assert webhook_secret() == "own"
    with override_settings(SENDCLOUD_WEBHOOK_SECRET="   ", SENDCLOUD_SECRET_KEY=" key "):
        assert webhook_secret() == "key"
    with override_settings(SENDCLOUD_WEBHOOK_SECRET="", SENDCLOUD_SECRET_KEY="  "):
        assert webhook_secret() == ""


def _import_prod(**sendcloud: str) -> subprocess.CompletedProcess[str]:
    """Import config.settings.prod in a clean interpreter with a complete, valid environment
    (apart from the Sendcloud keys given) and return the outcome."""
    root = Path(__file__).resolve().parents[3]
    env = {
        **os.environ,
        "SECRET_KEY": "x" * 50,
        "DATABASE_URL": "postgres://u:p@localhost:5432/db",
        "ALLOWED_HOSTS": "example.test",
        "IP_HASH_SALT": "salt-for-the-prod-import-test",
        "OWNER_ALERT_EMAIL": "owner@example.test",
        "SITE_URL": "https://example.test",
        "PICKUP_PIN_KEY": "k" * 32,
        "ORDERS_CHECKOUT_DEV_PREVIEW": "False",
        "ORDERS_CHECKOUT_OPEN": "False",
        "SENDCLOUD_PUBLIC_KEY": "",
        "SENDCLOUD_SECRET_KEY": "",
        "SENDCLOUD_SHIPPING_OPTION_CODE": "",
        "SENDCLOUD_SENDER_ADDRESS_ID": "",
        "SENDCLOUD_WEBHOOK_SECRET": "",
        **sendcloud,
    }
    code = "import sys; sys.path.insert(0, sys.argv[1]); import config.settings.prod"
    return subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code, str(root)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


ALL_FOUR = {
    "SENDCLOUD_PUBLIC_KEY": "pub",
    "SENDCLOUD_SECRET_KEY": "sec",
    "SENDCLOUD_SHIPPING_OPTION_CODE": "brt:standard",
}


def test_prod_accepts_a_valid_sendcloud_setup():
    done = _import_prod(**ALL_FOUR, SENDCLOUD_SENDER_ADDRESS_ID="55")
    assert done.returncode == 0, done.stderr[-400:]


@pytest.mark.parametrize("bad", ["abc", "0", "-4", "5.5"])
def test_prod_refuses_a_bad_sender_address_id(bad):
    done = _import_prod(**ALL_FOUR, SENDCLOUD_SENDER_ADDRESS_ID=bad)
    assert done.returncode != 0
    assert "SENDCLOUD_SENDER_ADDRESS_ID must be a positive whole number" in done.stderr


def test_prod_refuses_a_whitespace_only_webhook_secret():
    done = _import_prod(
        **ALL_FOUR, SENDCLOUD_SENDER_ADDRESS_ID="55", SENDCLOUD_WEBHOOK_SECRET="   "
    )
    assert done.returncode != 0 and "SENDCLOUD_WEBHOOK_SECRET" in done.stderr
