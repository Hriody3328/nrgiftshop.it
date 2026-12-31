"""Shared fixtures and helpers of the plan-007 S1 account tests."""

import re
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import translation

from apps.accounts.models import Address, CustomerProfile, User
from apps.core.models import RateBucket

INLINE_SCRIPT = re.compile(
    r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/(?:ld\+)?json\")[^>]*>", re.I
)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)


class _NotAtomic:
    """pytest-django wraps each test in a transaction, which the limiter refuses: look the same
    as a real request (autocommit) for the limiter only."""

    in_atomic_block = False

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.fixture(autouse=True)
def _account_env(monkeypatch):
    from apps.core import ratelimit

    monkeypatch.setattr(ratelimit, "connection", _NotAtomic(ratelimit.connection))
    pinned = datetime(2026, 12, 15, 10, 5, tzinfo=UTC)  # mid-window: no counter reset mid-test
    monkeypatch.setattr(ratelimit, "timezone", SimpleNamespace(now=lambda: pinned))
    cache.clear()
    RateBucket.objects.all().delete()
    with override_settings(STOREFRONT_CART_ENABLED=True, ORDERS_CHECKOUT_OPEN=True):
        yield


def u(name: str, *args, lang: str = "en") -> str:
    with translation.override(lang):
        return reverse(f"storefront:{name}", args=list(args))


def fresh(client: Client, user: User) -> None:
    """Stamp the session as freshly authenticated (what a login or reauthentication does)."""
    session = client.session
    session["nr_auth"] = {"uid": user.pk, "at": int(time.time())}
    session.save()


def customer_in(client: Client, user: User) -> User:
    client.force_login(user)
    return user


def add_address(user: User, **kw) -> Address:
    data = {
        "recipient_name": "Maria Rossi",
        "street": "Via Roma 1",
        "cap": "50100",
        "city": "Firenze",
        "province": "FI",
    }
    data.update(kw)
    return Address.objects.create(user=user, **data)


def phone_of(user: User) -> str:
    return CustomerProfile.objects.get(user=user).phone
