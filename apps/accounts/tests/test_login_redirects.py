"""Where a login lands (plan-007 T23). `next` beats the adapter; external `next` is ignored."""

import pytest
from allauth.account.adapter import get_adapter
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import translation

from apps.accounts.models import User

pytestmark = pytest.mark.django_db

PW = "pw-Str0ng!pass"


def shop(name, lang="it"):
    """The real storefront URL of a route name in one language."""
    with translation.override(lang):
        return reverse(f"storefront:{name}")


def _login(client, email, **extra):
    return client.post(reverse("account_login"), {"login": email, "password": PW, **extra})


def _request(user, session=None):
    request = RequestFactory().get("/x/")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.session.update(session or {})
    request.user = user
    return request


def test_a_customer_goes_to_the_account_home(client):
    User.objects.create_user("c@example.test", PW, role="customer")
    assert _login(client, "c@example.test")["Location"] == shop("account")


def test_the_account_language_is_used_without_a_browsed_language(client):
    User.objects.create_user("c@example.test", PW, role="customer", language="en")
    assert _login(client, "c@example.test")["Location"] == shop("account", "en")


def test_staff_and_owner_go_to_the_portal(client, make_user):
    make_user("s@example.test", "staff")
    assert _login(client, "s@example.test")["Location"] == "/portal/"


def test_a_safe_next_wins_and_an_external_one_is_ignored(client):
    User.objects.create_user("c@example.test", PW, role="customer")
    response = _login(client, "c@example.test", next="/it/cart/")
    assert response["Location"] == "/it/cart/"
    client.logout()
    response = _login(client, "c@example.test", next="https://evil.example/x")
    assert response["Location"] == shop("account")


def test_the_browsed_shop_language_decides_the_url():
    user = User.objects.create_user("c@example.test", PW, role="customer", language="it")
    adapter = get_adapter()
    request = _request(user, {"nr_lang": "en"})
    assert adapter.get_login_redirect_url(request) == shop("account", "en")
    assert adapter.get_signup_redirect_url(request) == shop("account_profile", "en") + "?welcome=1"
    assert adapter.get_password_change_redirect_url(request) == shop("account_settings", "en")


def test_staff_redirects_are_allauth_defaults(make_user):
    staff = make_user("s@example.test", "staff")
    adapter = get_adapter()
    request = _request(staff)
    assert adapter.get_login_redirect_url(request) == "/portal/"
    assert adapter.get_password_change_redirect_url(request) == reverse("account_change_password")


def test_an_anonymous_logout_redirect_still_works():
    assert get_adapter().get_logout_redirect_url(_request(AnonymousUser())) == "/"
