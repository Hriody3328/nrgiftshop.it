"""System checks of customer sign-in (plan-007 T28)."""

import pytest

from apps.accounts import checks


def ids(found):
    return [message.id for message in found]


def test_w001_enabled_without_google_keys(settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True
    settings.GOOGLE_OAUTH_CONFIGURED = False
    assert ids(checks.check_google_keys(None)) == ["accounts.W001"]
    settings.GOOGLE_OAUTH_CONFIGURED = True
    assert checks.check_google_keys(None) == []
    settings.CUSTOMER_ACCOUNTS_ENABLED = False
    settings.GOOGLE_OAUTH_CONFIGURED = False
    assert checks.check_google_keys(None) == []


def test_w002_http_scheme_outside_debug(settings):
    settings.DEBUG = False
    settings.ACCOUNT_DEFAULT_HTTP_PROTOCOL = "http"
    assert ids(checks.check_https_protocol(None)) == ["accounts.W002"]
    settings.ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"
    assert checks.check_https_protocol(None) == []
    settings.DEBUG = True
    settings.ACCOUNT_DEFAULT_HTTP_PROTOCOL = "http"
    assert checks.check_https_protocol(None) == []


def test_the_checks_are_registered():
    from django.core.checks.registry import registry

    assert checks.check_google_keys in registry.registered_checks
    assert checks.check_https_protocol in registry.registered_checks


def test_prod_settings_set_the_https_scheme():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[3] / "config/settings/server.py").read_text("utf-8")
    assert 'ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"' in text


@pytest.mark.django_db
def test_the_daily_session_cleanup_is_registered():
    from apps.core import tick_registry

    task = tick_registry.get_task("accounts_clearsessions")
    assert task is not None
    assert task.func() is None  # runs clear_expired without error
