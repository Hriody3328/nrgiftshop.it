"""plan-007 T07 / T08: the session epoch ends every session of one user."""

import inspect

import pytest
from django.contrib.auth import get_user
from django.contrib.auth.base_user import AbstractBaseUser
from django.test import Client, RequestFactory, override_settings

from apps.accounts import customer_services
from apps.accounts.models import User
from apps.audit.models import ActivityLog

pytestmark = pytest.mark.django_db

PASSWORD = "pw-Str0ng!pass"


def _logged_in(client: Client) -> bool:
    request = RequestFactory().get("/")
    request.session = client.session
    return get_user(request).is_authenticated


def test_django_private_method_signature_is_locked():
    # `_get_session_auth_hash` is private Django API: a change there must fail here first.
    params = list(inspect.signature(AbstractBaseUser._get_session_auth_hash).parameters)
    assert params == ["self", "secret"]


def test_epoch_zero_keeps_the_default_hash(customer):
    assert customer.session_epoch == 0
    assert customer._get_session_auth_hash() == AbstractBaseUser._get_session_auth_hash(customer)
    assert customer.get_session_auth_hash() == AbstractBaseUser._get_session_auth_hash(customer)


def test_a_bump_changes_the_hash(customer):
    before = customer.get_session_auth_hash()
    customer.session_epoch = 1
    after = customer.get_session_auth_hash()
    assert after != before
    customer.session_epoch = 2
    assert customer.get_session_auth_hash() not in (before, after)


def test_bump_ends_an_existing_session(customer):
    client = Client()
    assert client.login(username=customer.email, password=PASSWORD)
    assert _logged_in(client)
    User.objects.filter(pk=customer.pk).update(session_epoch=1)
    assert not _logged_in(client)


def test_fallback_secret_path_still_works(customer):
    User.objects.filter(pk=customer.pk).update(session_epoch=3)
    with override_settings(SECRET_KEY="old-secret-key-for-test-" * 3, SECRET_KEY_FALLBACKS=[]):
        client = Client()
        assert client.login(username=customer.email, password=PASSWORD)
        assert _logged_in(client)
    with override_settings(
        SECRET_KEY="new-secret-key-for-test-" * 3,
        SECRET_KEY_FALLBACKS=["old-secret-key-for-test-" * 3],
    ):
        assert _logged_in(client)
    with override_settings(SECRET_KEY="new-secret-key-for-test-" * 3, SECRET_KEY_FALLBACKS=[]):
        assert not _logged_in(client)


def test_sign_out_everywhere_ends_all_sessions_and_logs(customer):
    one, two, other = Client(), Client(), Client()
    for c in (one, two):
        assert c.login(username=customer.email, password=PASSWORD)
    stranger = User.objects.create_user("x@example.test", PASSWORD, role="customer")
    assert other.login(username=stranger.email, password=PASSWORD)
    assert customer_services.sign_out_everywhere(customer) == 1
    assert customer.session_epoch == 1
    assert not _logged_in(one) and not _logged_in(two)
    assert _logged_in(other)
    row = ActivityLog.objects.get(action="customer.signed_out_everywhere")
    assert row.object_id == str(customer.pk) and row.data == {}
    assert customer_services.sign_out_everywhere(customer) == 2
