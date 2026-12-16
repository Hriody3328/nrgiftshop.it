"""Fix round 1 / L4 + L5: the reset request takes the same time for every email, and a reset
link is sent at most once a minute per address."""

import time
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.urls import reverse

from apps.accounts import forms
from apps.accounts.models import User

pytestmark = pytest.mark.django_db

PW = "pw-Str0ng!pass"


@pytest.fixture(autouse=True)
def _clean_cache(monkeypatch):
    cache.clear()
    # The conftest zeroes it. Sleeping is faked here, so a long floor costs nothing and the real
    # work of a request on a busy machine can never outlast it (that made the test flaky).
    monkeypatch.setattr(forms, "RESET_MIN_SECONDS", 30.0)


def _fake_time(monkeypatch, ticks=None):
    """Replace the module's `time` (patching `time.sleep` itself would hit everything)."""
    naps: list[float] = []
    clock = iter(ticks) if ticks is not None else None
    fake = SimpleNamespace(
        monotonic=(lambda: next(clock)) if clock else time.monotonic, sleep=naps.append
    )
    monkeypatch.setattr(forms, "time", fake)
    return naps


def _slept(monkeypatch, client, email):
    naps = _fake_time(monkeypatch)
    client.post(reverse("account_reset_password"), {"email": email})
    return naps


def test_known_and_unknown_emails_are_padded_to_the_same_minimum(client, monkeypatch):
    User.objects.create_user("c@example.test", PW, role="customer")
    User.objects.create_user("g@example.test", None, role="customer")
    for email in ("c@example.test", "g@example.test", "nobody@example.test"):
        cache.clear()
        naps = _slept(monkeypatch, client, email)
        assert len(naps) == 1, email
        assert 0 < naps[0] <= forms.RESET_MIN_SECONDS, email


def test_no_padding_beyond_the_minimum_when_the_work_was_slow(client, monkeypatch):
    naps = _fake_time(monkeypatch, [100.0, 100.0 + forms.RESET_MIN_SECONDS + 1])
    client.post(reverse("account_reset_password"), {"email": "nobody@example.test"})
    assert naps == []


def test_floor_sits_above_a_normal_smtp_send():
    from importlib import reload

    assert reload(forms).RESET_MIN_SECONDS >= 2.0


@pytest.mark.parametrize("password", [PW, None], ids=["reset-link", "google-hint"])
def test_a_failed_send_answers_like_an_unknown_email(client, monkeypatch, caplog, password):
    """SMTP down: a known address must not answer 500 while an unknown one redirects."""
    User.objects.create_user("c@example.test", password, role="customer")
    _fake_time(monkeypatch)

    calls: list[int] = []

    def boom(*args, **kwargs):
        calls.append(1)
        raise OSError("smtp down for c@example.test")

    monkeypatch.setattr(forms.get_adapter().__class__, "send_mail", boom)
    known = client.post(reverse("account_reset_password"), {"email": "c@example.test"})
    assert calls, "the send path was not reached"
    cache.clear()
    unknown = client.post(reverse("account_reset_password"), {"email": "nobody@example.test"})
    assert known.status_code == unknown.status_code == 302
    assert known["Location"] == unknown["Location"]
    assert "c@example.test" not in caplog.text


def test_reset_link_rate_limit_is_one_per_minute_per_address(settings):
    assert settings.ACCOUNT_RATE_LIMITS["reset_password"] == "20/m/ip,1/m/key"
    assert settings.ACCOUNT_RATE_LIMITS["login"] == "30/m/ip"  # the others are kept
    from allauth.account import app_settings

    assert app_settings.RATE_LIMITS["reset_password"] == "20/m/ip,1/m/key"
