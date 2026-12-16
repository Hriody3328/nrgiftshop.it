"""Fresh authentication stamp and the customer guard on allauth URLs (plan-007 T25)."""

import time

import pytest
from allauth.account.internal.flows.login import record_authentication
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts import reauth
from apps.accounts.models import User
from apps.accounts.tests.test_google_adapter import make_request, shop

pytestmark = pytest.mark.django_db

PW = "pw-Str0ng!pass"


def _google_only_customer():
    user = User.objects.create_user("g@example.test", None, role="customer")
    assert not user.has_usable_password()
    return user


def _stamp(client, user, age):
    session = client.session
    session["nr_auth"] = {"uid": user.pk, "at": int(time.time()) - age}
    session.save()


def test_is_fresh_needs_the_same_user_and_a_recent_stamp(settings):
    user = User.objects.create_user("c@example.test", PW, role="customer")
    other = User.objects.create_user("o@example.test", PW, role="customer")
    request = make_request(user=user)
    assert not reauth.is_fresh(request)
    reauth.mark(request, user)
    assert reauth.is_fresh(request)
    request.session["nr_auth"]["at"] = int(time.time()) - settings.CUSTOMER_REAUTH_SECONDS - 5
    assert not reauth.is_fresh(request)
    reauth.mark(request, other)  # a stamp of someone else
    assert not reauth.is_fresh(request)
    request.user = AnonymousUser()
    assert not reauth.is_fresh(request)


def test_the_allauth_signal_stamps_customers_only(make_user):
    customer = User.objects.create_user("c@example.test", PW, role="customer")
    request = make_request(user=customer)
    request.session.pop("nr_auth", None)
    record_authentication(request, customer, "password")
    assert reauth.is_fresh(request)
    staff = make_user("s@example.test", "staff")
    request = make_request(user=staff)
    record_authentication(request, staff, "password")
    assert "nr_auth" not in request.session
    request = make_request(user=customer)
    request.session.pop("nr_auth", None)
    record_authentication(request, customer, "password_reset")
    assert "nr_auth" not in request.session


def test_set_password_with_a_stale_stamp_goes_to_confirm(client):
    user = _google_only_customer()
    client.force_login(user)
    response = client.get(reverse("account_set_password"))
    assert response.status_code == 302
    assert response["Location"].startswith(shop("account_confirm") + "?next=")
    assert "password%2Fset" in response["Location"]
    _stamp(client, user, age=600)
    assert client.get(reverse("account_set_password")).status_code == 302


def test_set_password_with_a_fresh_stamp_opens(client):
    user = _google_only_customer()
    client.force_login(user)
    _stamp(client, user, age=10)
    assert client.get(reverse("account_set_password")).status_code == 200


def test_reauthenticate_without_a_password_goes_to_confirm(client):
    user = _google_only_customer()
    client.force_login(user)
    response = client.get(reverse("account_reauthenticate"))
    assert response.status_code == 302
    assert response["Location"].startswith(shop("account_confirm"))


def test_two_factor_pages_do_not_exist_for_customers(client, make_user):
    client.force_login(User.objects.create_user("c@example.test", PW, role="customer"))
    assert client.get("/accounts/2fa/").status_code == 404
    assert client.get("/accounts/2fa/totp/activate/").status_code == 404
    client.logout()
    client.force_login(make_user("s@example.test", "staff"))
    assert client.get("/accounts/2fa/").status_code != 404


def test_staff_set_password_is_not_guarded(client, make_user):
    client.force_login(make_user("s@example.test", "staff"))
    response = client.get(reverse("account_set_password"))
    assert shop("account_confirm") not in response.get("Location", "")


def test_guard_ignores_anonymous_requests():
    from apps.accounts.middleware import CustomerAuthGuardMiddleware

    request = RequestFactory().get("/accounts/password/set/")
    request.user = AnonymousUser()
    middleware = CustomerAuthGuardMiddleware(lambda r: None)
    assert middleware.process_view(request, lambda r: None, (), {}) is None


def test_stale_post_to_set_password_never_sets_it(client):  # S11 (T25)
    user = _google_only_customer()
    client.force_login(user)
    _stamp(client, user, age=600)
    new = {"password1": "Brand-New-Pass-77!", "password2": "Brand-New-Pass-77!"}
    response = client.post(reverse("account_set_password"), new)
    assert response.status_code == 302
    assert response["Location"].startswith(shop("account_confirm"))
    user.refresh_from_db()
    assert not user.has_usable_password()


def test_a_stamp_of_another_user_does_not_open_set_password(client):  # S11 (T25)
    user = _google_only_customer()
    other = User.objects.create_user("o@example.test", PW, role="customer")
    client.force_login(user)
    _stamp(client, other, age=5)  # fresh, but for somebody else
    assert client.get(reverse("account_set_password")).status_code == 302


def test_fresh_post_to_set_password_sets_it(client):  # T25 (guard lets a fresh session through)
    user = _google_only_customer()
    client.force_login(user)
    _stamp(client, user, age=5)
    new = {"password1": "Brand-New-Pass-77!", "password2": "Brand-New-Pass-77!"}
    client.post(reverse("account_set_password"), new)
    user.refresh_from_db()
    assert user.has_usable_password()
