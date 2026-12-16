"""Fix round 1 / L2: the Google connect re-checks the user on the locked row."""

import pytest
from allauth.core import context
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import get_adapter
from allauth.socialaccount.models import SocialAccount
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.tests.test_google_adapter import customer, make_request, payload

pytestmark = pytest.mark.django_db


def _connect(stale: User) -> None:
    request = make_request()
    with context.request_context(request):
        adapter = get_adapter()
        sociallogin = adapter.get_provider(request, "google").sociallogin_from_response(
            request, payload()
        )
        sociallogin.state = {"process": "login"}
        adapter._connect(request, sociallogin, stale, "ada@example.test")


def _snapshot(pk: int):
    row = User.objects.get(pk=pk)
    return (row.password, row.is_active, row.erased_at, row.email)


def test_connect_with_a_stale_row_after_deactivation_is_refused():
    user = customer()
    stale = User.objects.get(pk=user.pk)
    User.objects.filter(pk=user.pk).update(is_active=False)
    before = _snapshot(user.pk)
    with pytest.raises(ImmediateHttpResponse):
        _connect(stale)
    assert _snapshot(user.pk) == before
    assert not SocialAccount.objects.exists()


def test_connect_with_a_stale_row_after_erasure_is_refused():
    user = customer()
    stale = User.objects.get(pk=user.pk)
    User.objects.filter(pk=user.pk).update(erased_at=timezone.now(), is_active=False)
    with pytest.raises(ImmediateHttpResponse):
        _connect(stale)
    assert not SocialAccount.objects.exists()


def test_connect_when_a_google_account_appeared_meanwhile_is_refused():
    user = customer()
    stale = User.objects.get(pk=user.pk)
    SocialAccount.objects.create(user=user, provider="google", uid="other", extra_data={})
    with pytest.raises(ImmediateHttpResponse):
        _connect(stale)
    assert SocialAccount.objects.filter(user=user).count() == 1
