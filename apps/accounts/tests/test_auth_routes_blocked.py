"""Routes that must not exist for customers, and Google routes without keys (plan-007 T22)."""

import pytest
from django.test import Client
from django.urls import reverse

pytestmark = pytest.mark.django_db

BLOCKED = [
    "/accounts/signup/",
    "/accounts/email/",
    "/accounts/3rdparty/",
    "/accounts/3rdparty/signup/",
    "/accounts/social/signup/",
    "/accounts/social/connections/",
    "/accounts/google/login/token/",
]


@pytest.mark.parametrize("path", BLOCKED)
def test_the_seven_routes_answer_404(client, path):
    assert client.get(path).status_code == 404
    assert client.post(path).status_code == 404


def test_one_tap_is_a_404_not_a_csrf_403():
    client = Client(enforce_csrf_checks=True)
    assert client.post("/accounts/google/login/token/", {"credential": "x"}).status_code == 404


def test_allauth_pages_we_still_use_are_open(client):
    assert client.get(reverse("socialaccount_login_cancelled")).status_code == 200
    assert (
        client.get(reverse("socialaccount_login_error")).status_code == 401
    )  # allauth's error page
    assert client.get(reverse("account_reset_password")).status_code == 200


def test_google_login_is_served_when_configured(client):
    assert reverse("google_login") == "/accounts/google/login/"
    assert client.get(reverse("google_login")).status_code == 200  # the "continue" page (GET)


def test_google_routes_answer_404_when_google_is_not_configured(client, settings):
    settings.GOOGLE_OAUTH_CONFIGURED = False
    for path in (
        "/accounts/google/login/",
        "/accounts/google/login/callback/",
        "/accounts/google/",
    ):
        assert client.get(path).status_code == 404
        assert client.post(path).status_code == 404
    assert client.get(reverse("account_login")).status_code == 200  # staff login unaffected
