# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-007 S1: settings, language, newsletter, log out everywhere (T69)."""

import pytest

from apps.accounts.models import ConsentRecord, CustomerProfile
from apps.orders.tests.conftest import owner, shop_ready
from apps.orders.tests.svc import make_customer
from apps.storefront.tests.account_helpers import _account_env, u

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


def test_settings_shows_login_methods_and_privacy_links(client):
    user = make_customer()
    client.force_login(user)
    html = client.get(u("account_settings")).text
    assert "Login methods" in html and "Change password" in html
    assert u("account_export") in html and u("account_delete") in html
    assert "Not connected" in html  # no Google SocialAccount yet


def test_settings_for_a_google_only_customer_offers_set_password(client):
    user = make_customer()
    user.set_unusable_password()
    user.save(update_fields=["password"])
    client.force_login(user)
    html = client.get(u("account_settings")).text
    assert "Set a password" in html and "/accounts/password/set/" in html


def test_language_post_saves_and_lands_on_the_new_prefix(client):
    user = make_customer()
    client.force_login(user)
    r = client.post(u("account_language"), {"language": "it"})
    assert r.status_code == 303 and r["Location"] == u("account_settings", lang="it")
    user.refresh_from_db()
    assert user.language == "it"
    r = client.post(u("account_language"), {"language": "en"})
    assert r["Location"] == u("account_settings", lang="en")
    user.refresh_from_db()
    assert user.language == "en" and client.session["nr_lang"] == "en"
    assert "Language saved." in client.get(r["Location"]).text


def test_language_rejects_unknown_codes(client):
    user = make_customer()
    before = user.language
    client.force_login(user)
    r = client.post(u("account_language"), {"language": "xx"})
    assert r.status_code == 303 and r["Location"] == u("account_settings")
    user.refresh_from_db()
    assert user.language == before


def test_newsletter_on_and_off_records_consent(client):
    user = make_customer()
    client.force_login(user)
    r = client.post(u("account_newsletter"), {"on": "on"})
    assert r.status_code == 303
    assert CustomerProfile.objects.get(user=user).newsletter_opt_in is True
    assert ConsentRecord.objects.filter(user=user, kind="newsletter", granted=True).count() == 1
    assert "You will receive our newsletter." in client.get(r["Location"]).text
    client.post(u("account_newsletter"), {})
    assert CustomerProfile.objects.get(user=user).newsletter_opt_in is False
    assert ConsentRecord.objects.filter(user=user, kind="newsletter", granted=False).count() == 1


def test_sign_out_everywhere_logs_out_every_device(client):
    from django.test import Client

    user = make_customer()
    other = Client()
    other.force_login(user)
    client.force_login(user)
    r = client.post(u("account_signout_all"))
    assert r.status_code == 303 and r["Location"] == u("login")
    assert client.get(u("account")).status_code == 302  # this device is out
    assert other.get(u("account")).status_code == 302  # and the other one
    assert "logged out of all devices" in client.get(u("login")).text


def test_settings_writes_need_post_and_a_customer(client, owner):
    for name in ("account_language", "account_newsletter", "account_signout_all"):
        client.force_login(make_customer())
        assert client.get(u(name)).status_code == 405
        client.force_login(owner)
        assert client.post(u(name)).status_code == 302
        client.logout()
        assert client.post(u(name)).status_code == 302
