"""`auth_layout` picks the base template of the allauth pages (plan-007 T29)."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.context_processors import PORTAL_LAYOUT, STOREFRONT_LAYOUT, auth_layout
from apps.accounts.models import User

pytestmark = pytest.mark.django_db


def layout(path, user=None):
    request = RequestFactory().get(path)
    request.user = user or AnonymousUser()
    return auth_layout(request)["auth_layout"]


@pytest.mark.parametrize("path", ["/accounts/login/", "/accounts/2fa/authenticate/"])
def test_anonymous_staff_login_and_2fa_use_the_portal(path):
    assert layout(path) == PORTAL_LAYOUT


@pytest.mark.parametrize(
    "path", ["/accounts/password/reset/", "/accounts/3rdparty/login/error/", "/accounts/logout/"]
)
def test_anonymous_reset_and_error_pages_use_the_storefront(path):
    assert layout(path) == STOREFRONT_LAYOUT


def test_customers_always_use_the_storefront():
    customer = User.objects.create_user("c@example.test", "pw-Str0ng!pass", role="customer")
    assert layout("/accounts/password/set/", customer) == STOREFRONT_LAYOUT
    assert layout("/accounts/login/", customer) == STOREFRONT_LAYOUT


def test_staff_and_owner_use_the_portal(make_user):
    for role in ("staff", "owner"):
        assert layout("/accounts/password/change/", make_user(f"{role}@example.test", role)) == (
            PORTAL_LAYOUT
        )


def test_the_context_processor_is_registered(settings):
    options = settings.TEMPLATES[0]["OPTIONS"]["context_processors"]
    assert "apps.accounts.context_processors.auth_layout" in options


def test_a_changed_password_page_leads_to_the_log_in(client, settings):
    settings.CUSTOMER_ACCOUNTS_ENABLED = True
    html = client.get("/accounts/password/reset/key/done/").content.decode()
    assert reverse("storefront:login") in html and "/accounts/login/" in html
