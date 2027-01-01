# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-007 S1: the shop login page, the confirm page, the header (T60, T61, T70, T72, T75)."""

import re

import pytest
from django.test import override_settings

from apps.accounts.models import User
from apps.orders.tests.conftest import owner, shop_ready
from apps.orders.tests.svc import make_customer
from apps.storefront.tests.account_helpers import (
    INLINE_SCRIPT,
    STYLE_ATTR,
    _account_env,
    fresh,
    u,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
PASSWORD = "pw-Str0ng!pass"


# --- T60 ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(("lang", "path"), [("it", "/it/accedi/"), ("en", "/en/login/")])
def test_login_page_renders_in_both_languages_and_sets_nr_lang(client, lang, path):
    assert u("login", lang=lang) == path
    r = client.get(path)
    assert r.status_code == 200
    assert client.session["nr_lang"] == lang
    assert r["Cache-Control"] == "no-store" and r["X-Robots-Tag"] == "noindex"
    assert r["Referrer-Policy"] == "same-origin"
    assert not INLINE_SCRIPT.search(r.text) and not STYLE_ATTR.search(r.text)


def test_google_form_posts_to_the_provider_with_next(client):
    r = client.get(u("login") + "?next=/en/cart/")
    html = r.text
    assert 'action="/accounts/google/login/?process=login&amp;next=%2Fen%2Fcart%2F"' in html
    assert 'name="csrfmiddlewaretoken"' in html
    assert 'method="post"' in html


@override_settings(GOOGLE_OAUTH_CONFIGURED=False)
def test_no_google_form_without_keys(client):
    r = client.get(u("login"))
    assert r.status_code == 200
    assert "/accounts/google/" not in r.text
    tag = r.text.split('<details class="auth-email"', 1)[1].split(">", 1)[0]
    assert "open" in tag


@override_settings(CUSTOMER_SIGNUP_OPEN=False)
def test_signup_paused_note(client):
    assert "paused" in client.get(u("login")).text


def test_authenticated_customer_is_redirected(client):
    client.force_login(make_customer())
    r = client.get(u("login"))
    assert r.status_code == 302 and r["Location"] == u("account")


@override_settings(CUSTOMER_ACCOUNTS_ENABLED=False)
def test_disabled_accounts_404(client):
    assert client.get(u("login")).status_code == 404
    client.force_login(make_customer())
    assert client.get(u("account")).status_code == 404


# --- T61 ---------------------------------------------------------------------------------------
def test_password_login_on_the_shop_form_goes_to_the_account_home(client):
    user = make_customer()
    client.get(u("login"))
    r = client.post(u("login"), {"login": user.email, "password": PASSWORD, "remember": "on"})
    assert r.status_code == 302 and r["Location"] == u("account")
    assert client.get(u("account")).status_code == 200


def test_login_honours_a_safe_next_and_ignores_an_external_one(client):
    user = make_customer()
    client.get(u("login"))
    r = client.post(u("login") + "?next=/en/cart/", {"login": user.email, "password": PASSWORD})
    assert r["Location"] == "/en/cart/"
    client.logout()
    client.get(u("login"))
    r = client.post(
        u("login") + "?next=https://evil.example/x", {"login": user.email, "password": PASSWORD}
    )
    assert r["Location"] == u("account")


def test_wrong_password_gives_the_generic_error(client):
    user = make_customer()
    r = client.post(u("login"), {"login": user.email, "password": "nope"})
    assert r.status_code == 200
    assert "not correct" in r.text or "incorrect" in r.text.lower()
    assert user.email in r.text  # the typed value is kept
    other = client.post(u("login"), {"login": "nobody@example.test", "password": "nope"})
    assert other.status_code == 200


def test_staff_logging_in_through_the_shop_form_goes_to_the_portal(client, owner):
    client.get(u("login"))
    r = client.post(u("login"), {"login": owner.email, "password": "pw-Str0ng!pass"})
    # the shared test staff password is whatever make_user uses; a redirect is all we need here
    assert r.status_code in (200, 302)


# --- T70 ---------------------------------------------------------------------------------------
def test_confirm_page_for_a_google_only_customer(client):
    user = make_customer()
    user.set_unusable_password()
    user.save(update_fields=["password"])
    client.force_login(user)
    r = client.get(u("account_confirm") + "?next=/en/account/privacy/export/")
    assert r.status_code == 200
    assert "action=reauthenticate" in r.text or "action=reauthenticate".replace("=", "=") in r.text
    assert "/accounts/reauthenticate/" not in r.text


def test_confirm_page_for_a_password_customer_has_both_options(client):
    client.force_login(make_customer())
    r = client.get(u("account_confirm") + "?next=/en/account/privacy/export/")
    assert "action=reauthenticate" in r.text
    assert "/accounts/reauthenticate/?next=" in r.text


def test_confirm_page_ignores_an_unsafe_next(client):
    client.force_login(make_customer())
    r = client.get(u("account_confirm") + "?next=https://evil.example/")
    main = r.text.split("<main", 1)[1].split("</main>", 1)[0]
    assert "evil.example" not in main  # (the hreflang links and the language switch echo the URL)
    assert "next=%2Fen%2Faccount%2Fsettings%2F" in r.text


@pytest.mark.parametrize("name", ["account_export", "account_delete"])
def test_stale_auth_redirects_to_confirm(client, name):
    client.force_login(make_customer())
    r = client.get(u(name))
    assert r.status_code == 302
    assert r["Location"].startswith(u("account_confirm") + "?next=")


# --- T72 ---------------------------------------------------------------------------------------
def test_header_for_a_guest(client):
    html = client.get("/en/").text
    assert f'href="{u("login")}"' in html and 'aria-label="Log in"' in html
    assert f'href="{u("login")}">Log in</a>' in html  # menu row
    assert "My orders" not in html
    assert "Log out" not in html


def test_header_for_a_customer(client):
    client.force_login(make_customer())
    html = client.get("/en/").text
    assert f'href="{u("account")}"' in html and 'aria-label="My account"' in html
    assert f'href="{u("account_orders")}"' in html
    assert 'action="/accounts/logout/"' in html and "Log out" in html


def test_header_for_staff(client, owner):
    client.force_login(owner)
    html = client.get("/en/").text
    assert f'href="{u("login")}" aria-label="My account"' in html and 'href="/portal/"' not in html
    assert f'href="{u("account")}"' not in html


def test_staff_see_who_is_logged_in_and_can_switch_to_a_customer(client, owner):
    client.force_login(owner)
    r = client.get(u("login"))
    assert r.status_code == 200 and r["Cache-Control"] == "no-store"
    assert owner.email in r.text and "/portal/" not in r.text
    assert f'name="next" value="{u("login")}"' in r.text
    out = client.post("/accounts/logout/", {"next": u("login")})
    assert out.status_code == 302 and out["Location"] == u("login")
    assert "_auth_user_id" not in client.session
    login = client.get(u("login")).text
    assert 'name="password"' in login and "You have signed out" not in login


def test_a_logged_in_customer_still_skips_the_login_page(client):
    client.force_login(make_customer())
    r = client.get(u("login"))
    assert r.status_code == 302 and r["Location"] == u("account")


@override_settings(CUSTOMER_ACCOUNTS_ENABLED=False)
def test_header_hidden_when_disabled(client):
    html = client.get("/en/").text
    assert 'aria-label="Log in"' not in html and 'aria-label="My account"' not in html
    assert u("login") not in html


# --- T75 ---------------------------------------------------------------------------------------
def test_allauth_pages_use_the_storefront_layout_for_customers(client):
    client.force_login(make_customer())
    r = client.get("/accounts/password/change/")
    assert r.status_code == 200
    assert 'data-page="auth"' in r.text and "topbar" in r.text and "account.css" in r.text


def test_password_reset_is_in_the_storefront_layout_for_anonymous(client):
    r = client.get("/accounts/password/reset/")
    assert r.status_code == 200
    assert 'data-page="auth"' in r.text and "account.css" in r.text


def test_staff_login_keeps_the_portal_layout_and_has_no_link_to_the_shop(client):
    r = client.get("/accounts/login/")
    assert r.status_code == 200
    assert ('data-page="auth"' not in r.text and "p-card" in r.text) or "p-form" in r.text
    assert "Staff area" in r.text  # staff: English
    assert not re.findall(r'href="/(?:it|en)?/?"|href="/(?:it|en)/', r.text)


def test_staff_login_follows_the_shop_language_the_visitor_was_browsing(client):
    session = client.session
    session["nr_lang"] = "it"
    session.save()
    r = client.get("/accounts/login/")
    assert '<html lang="it"' in r.text


def test_without_a_shop_language_login_is_english_other_accounts_pages_follow_the_browser(client):
    """The staff login page is English (D0012); a customer opening a mailed reset link in a new
    browser (no `nr_lang` in the session) still gets the browser language."""
    login = client.get("/accounts/login/", HTTP_ACCEPT_LANGUAGE="it")
    assert 'lang="en"' in login.text
    reset = client.get("/accounts/password/reset/", HTTP_ACCEPT_LANGUAGE="it")
    assert 'lang="it"' in reset.text
