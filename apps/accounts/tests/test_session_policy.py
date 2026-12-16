"""Customer sessions last 7 days idle, staff 12 h (plan-007 T24, F22)."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.middleware import SessionPolicyMiddleware
from apps.accounts.models import User
from apps.accounts.tests.test_google_adapter import make_request, payload, run_google, shop

pytestmark = pytest.mark.django_db

PW = "pw-Str0ng!pass"
WEEK = 7 * 24 * 3600


def _login(client, email, **extra):
    client.post(reverse("account_login"), {"login": email, "password": PW, **extra})
    client.get(shop("account"))  # one more request: the middleware sets the expiry here


def test_remember_me_customer_gets_seven_days(client):
    User.objects.create_user("c@example.test", PW, role="customer")
    _login(client, "c@example.test", remember="on")
    assert client.session.get_expiry_age() == WEEK
    assert not client.session.get_expire_at_browser_close()


def test_a_browser_close_session_is_left_alone(client):
    User.objects.create_user("c@example.test", PW, role="customer")
    _login(client, "c@example.test")  # no "remember"
    assert client.session.get_expire_at_browser_close()


def test_staff_keep_twelve_hours(client, make_user):
    make_user("s@example.test", "staff")
    _login(client, "s@example.test", remember="on")
    assert client.session.get_expiry_age() == 12 * 3600


def test_a_google_login_gets_seven_days():
    request = make_request()
    run_google(request, payload())
    SessionPolicyMiddleware(lambda r: HttpResponse())(request)
    assert request.session.get_expiry_age() == WEEK


def test_customer_responses_are_private_unless_the_view_chose(client):
    User.objects.create_user("c@example.test", PW, role="customer")
    _login(client, "c@example.test", remember="on")
    # A page whose view sets no Cache-Control gets "private"; the account pages chose no-store.
    assert client.get(shop("privacy"))["Cache-Control"] == "private"
    assert client.get(shop("account"))["Cache-Control"] == "no-store"
    middleware = SessionPolicyMiddleware(lambda r: _with_cache(r))
    request = RequestFactory().get("/")
    request.session = client.session
    request.user = User.objects.get()
    assert middleware(request)["Cache-Control"] == "no-store"


def _with_cache(request):
    response = HttpResponse()
    response["Cache-Control"] = "no-store"
    return response


def test_anonymous_requests_are_untouched():
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    response = SessionPolicyMiddleware(lambda r: HttpResponse())(request)
    assert not response.has_header("Cache-Control")
