"""Change password in the portal's dialog (apps/portal/account_password.py): allauth's own form,
limit and finish, only shown in #pe-modal."""

import pytest
from django.core.cache import cache
from django.urls import reverse

from .orders_fixtures import *  # noqa: F403
from .orders_fixtures import PASSWORD

pytestmark = pytest.mark.django_db

URL = "/portal/account/password/"
HX = {"HTTP_HX_REQUEST": "true"}
NEW = "Nuova-Chiave-2027!"


@pytest.fixture(autouse=True)
def _fresh_limits():
    cache.clear()  # the allauth rate-limit counters live in the cache


def post(client, **data):
    return client.post(URL + "?modal=1", data, **HX)


def test_url_name():
    assert reverse("portal:password_change") == URL


def test_direct_visit_goes_to_allauths_page(owner_client):
    response = owner_client.get(URL)
    assert response.status_code == 302 and response["Location"] == reverse(
        "account_change_password"
    )


def test_only_portal_users(client, customer_client):
    assert client.get(URL + "?modal=1", **HX).status_code in (302, 403)
    assert customer_client.get(URL + "?modal=1", **HX).status_code == 403


@pytest.mark.parametrize("who", ["owner_client", "staff_client"])
def test_dialog_form_is_private_and_has_no_inline_script(request, who):
    client = request.getfixturevalue(who)
    response = client.get(URL + "?modal=1", **HX)
    html = response.content.decode()
    assert response.status_code == 200
    assert 'class="pe-dlg-form pw-step pw-change"' in html
    assert (
        'name="oldpassword"' in html and 'name="password1"' in html and 'name="password2"' in html
    )
    assert 'autocomplete="current-password"' in html and 'autocomplete="new-password"' in html
    assert "<script" not in html and " style=" not in html
    assert "no-store" in response["Cache-Control"]


def test_wrong_current_password_changes_nothing(owner_client, owner):
    response = post(owner_client, oldpassword="nope", password1=NEW, password2=NEW)
    assert response.status_code == 422
    assert 'class="fld has-error"' in response.content.decode()
    owner.refresh_from_db()
    assert owner.check_password(PASSWORD)


def test_new_passwords_must_match_and_pass_the_validators(owner_client, owner):
    assert (
        post(owner_client, oldpassword=PASSWORD, password1=NEW, password2=NEW + "x").status_code
        == 422
    )
    assert (
        post(
            owner_client, oldpassword=PASSWORD, password1="12345678", password2="12345678"
        ).status_code
        == 422
    )
    owner.refresh_from_db()
    assert owner.check_password(PASSWORD)


def test_right_change_keeps_this_session_and_shows_done(owner_client, owner):
    response = post(owner_client, oldpassword=PASSWORD, password1=NEW, password2=NEW)
    html = response.content.decode()
    assert response.status_code == 200 and "is-done" in html and "Password changed" in html
    owner.refresh_from_db()
    assert owner.check_password(NEW)
    # still signed in (allauth keeps the session hash), and no late "changed" toast on the next page
    page = owner_client.get(reverse("portal:home"))
    assert page.status_code == 200
    assert "successfully changed" not in page.content.decode()


def test_too_many_tries_are_refused(owner_client, owner):
    for _ in range(5):
        post(owner_client, oldpassword="nope", password1=NEW, password2=NEW)
    response = post(owner_client, oldpassword=PASSWORD, password1=NEW, password2=NEW)
    assert response.status_code == 429
    assert "Too many attempts" in response.content.decode()
    owner.refresh_from_db()
    assert owner.check_password(PASSWORD)


def test_account_links_open_the_dialog_and_keep_the_full_page_href(owner_client):
    html = owner_client.get(reverse("portal:home")).content.decode()
    assert f'data-pe-ensure="{URL}"' in html  # portal.js makes it a dialog link on the htmx shell
    assert f'href="{reverse("account_change_password")}"' in html
    assert '<template id="pe-modal-tpl">' in html


RESET = "/portal/account/password/reset/"


def test_reset_direct_visit_goes_to_allauths_page(owner_client):
    response = owner_client.get(RESET)
    assert response.status_code == 302
    assert response["Location"] == reverse("account_reset_password")


def test_reset_dialog_shows_the_own_address_and_no_field(owner_client, owner):
    html = owner_client.get(RESET + "?modal=1", **HX).content.decode()
    assert owner.email in html and 'name="email"' not in html
    assert f'hx-get="{URL}?modal=1"' in html  # back to Change password


@pytest.mark.parametrize("who", ["owner", "staff"])
def test_reset_sends_allauths_link_to_the_own_email_only(request, who, mailoutbox):
    user = request.getfixturevalue(who)
    client = request.getfixturevalue(f"{who}_client")
    # a posted address is ignored: the link goes to the signed-in user's own email
    response = client.post(RESET + "?modal=1", {"email": "someone@else.test"}, **HX)
    assert response.status_code == 200 and "Check your email" in response.content.decode()
    assert len(mailoutbox) == 1 and mailoutbox[0].to == [user.email]
    assert "/accounts/password/reset/key/" in mailoutbox[0].body


def test_reset_one_mail_a_minute(owner_client, mailoutbox):
    assert owner_client.post(RESET + "?modal=1", {}, **HX).status_code == 200
    again = owner_client.post(RESET + "?modal=1", {}, **HX)
    assert again.status_code == 429 and "Wait a minute" in again.content.decode()
    assert len(mailoutbox) == 1


def test_reset_only_portal_users(customer_client):
    assert customer_client.get(RESET + "?modal=1", **HX).status_code == 403
