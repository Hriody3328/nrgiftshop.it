"""Checkout keys: stateless, bound to an account or a session (build-b.md §1)."""

from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser

from apps.orders.cart import checkout_keys, session

pytestmark = pytest.mark.django_db


def test_issue_fits_the_column_and_validates_for_its_binding():
    key = checkout_keys.issue("c:abc")
    assert len(key) == 63
    nonce, _, mac = key.partition(".")
    assert (len(nonce), len(mac)) == (22, 40)
    assert checkout_keys.is_valid(key, "c:abc")


def test_key_is_not_valid_for_another_binding():
    key = checkout_keys.issue("c:abc")
    assert not checkout_keys.is_valid(key, "c:other")
    assert not checkout_keys.is_valid(key, "u:1")


@pytest.mark.parametrize("bad", ["", "x", "a.b", None, 5, "a" * 22 + "." + "0" * 40, "." * 63])
def test_garbage_is_invalid(bad):
    assert not checkout_keys.is_valid(bad, "c:abc")


def test_a_tampered_key_is_invalid():
    key = checkout_keys.issue("c:abc")
    flipped = key[:-1] + ("0" if key[-1] != "0" else "1")
    assert not checkout_keys.is_valid(flipped, "c:abc")


def test_keys_are_unique():
    assert len({checkout_keys.issue("c:abc") for _ in range(50)}) == 50


def test_binding_of_a_guest_uses_the_session_hash_and_creates_the_cart_id(make_user):
    req = SimpleNamespace(user=AnonymousUser(), session={})
    b = checkout_keys.binding(req)
    assert b == f"c:{session.session_hash(req.session)}"
    assert checkout_keys.binding(req) == b  # stable within the session


def test_binding_of_an_account_is_the_user(make_user):
    user = make_user("c@example.test", "customer")
    req = SimpleNamespace(user=user, session={})
    assert checkout_keys.binding(req) == f"u:{user.pk}"
    assert req.session == {}  # no cart_id needed for an account


def test_session_hash_is_sha256_of_the_cart_id():
    s: dict = {}
    assert session.cart_id(s) is None and session.session_hash(s) is None
    cid = session.cart_id(s, create=True)
    assert cid and session.cart_id(s) == cid
    assert len(session.session_hash(s) or "") == 64
