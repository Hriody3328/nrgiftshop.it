"""Forgot password: one screen for everyone, a different mail per kind of account
(plan-007 T26, T27, S11)."""

import pytest
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import translation

from apps.accounts.middleware import PortalLanguageMiddleware
from apps.accounts.models import User

pytestmark = pytest.mark.django_db

PW = "pw-Str0ng!pass"


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()


def _reset(client, email):
    return client.post(reverse("account_reset_password"), {"email": email})


def test_a_password_customer_gets_the_reset_link(client, mailoutbox):
    User.objects.create_user("c@example.test", PW, role="customer")
    _reset(client, "c@example.test")
    assert len(mailoutbox) == 1
    assert "/accounts/password/reset/key/" in mailoutbox[0].body


def test_a_google_only_customer_gets_the_hint_and_no_key(client, mailoutbox, settings):
    settings.SITE_URL = "https://shop.example.test"
    User.objects.create_user("g@example.test", None, role="customer", language="en")
    _reset(client, "g@example.test")
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.to == ["g@example.test"]
    assert "Google" in mail.subject and "/reset/key/" not in mail.body
    with translation.override("en"):
        login_path = reverse("storefront:login")
    assert f"https://shop.example.test{login_path}" in mail.body


def test_the_hint_mail_is_italian_for_an_italian_customer(client, mailoutbox):
    User.objects.create_user("g@example.test", None, role="customer", language="it")
    _reset(client, "g@example.test")
    assert "Accedi" in mailoutbox[0].subject


def test_an_unknown_address_gets_nothing(client, mailoutbox):
    _reset(client, "nobody@example.test")
    assert mailoutbox == []


def test_the_screen_is_the_same_for_every_kind_of_address(client):
    User.objects.create_user("c@example.test", PW, role="customer")
    User.objects.create_user("g@example.test", None, role="customer")
    answers = {
        (r.status_code, r.get("Location"))
        for r in (_reset(client, e) for e in ("c@example.test", "g@example.test", "x@example.test"))
    }
    assert len(answers) == 1


def test_a_second_request_within_a_minute_sends_no_second_hint(client, mailoutbox):
    User.objects.create_user("g@example.test", None, role="customer")
    _reset(client, "g@example.test")
    _reset(client, "g@example.test")
    assert len(mailoutbox) == 1
    cache.clear()  # the cooldown is a cache key: gone after a minute
    _reset(client, "g@example.test")
    assert len(mailoutbox) == 2


def test_staff_with_no_password_still_gets_the_reset_link(client, mailoutbox, make_user):
    staff = make_user("s@example.test", "staff")
    staff.set_unusable_password()
    staff.save(update_fields=["password"])
    _reset(client, "s@example.test")
    assert len(mailoutbox) == 1 and "/reset/key/" in mailoutbox[0].body


def _language_seen(path, user=None, session=None):
    from django.contrib.auth.models import AnonymousUser

    request = RequestFactory().get(path)
    request.session = session or {}
    request.user = user or AnonymousUser()
    seen = []

    def view(r):
        seen.append(translation.get_language())
        return HttpResponse()

    PortalLanguageMiddleware(view)(request)
    return seen[0]


def test_t27_an_anonymous_reset_page_follows_the_browsed_language():
    assert _language_seen("/accounts/password/reset/", session={"nr_lang": "en"}) == "en"
    with translation.override("en"):
        assert _language_seen("/accounts/password/reset/", session={"nr_lang": "it"}) == "it"
        assert _language_seen("/accounts/password/reset/") == "en"  # nothing stored: unchanged
        assert _language_seen("/it/cart/", session={"nr_lang": "it"}) == "en"  # shop pages: no
        assert _language_seen("/accounts/x/", session={"nr_lang": "xx"}) == "en"


def test_t27_a_customer_uses_the_account_language():
    user = User.objects.create_user("c@example.test", PW, role="customer", language="en")
    assert (
        _language_seen("/accounts/password/change/", user=user, session={"nr_lang": "it"}) == "en"
    )
