"""Fix round 1 / M3: a Google step is fresh authentication only when it proves it."""

import time

import pytest
from allauth.socialaccount.models import SocialAccount

from apps.accounts import reauth
from apps.accounts.models import User
from apps.accounts.tests.test_google_adapter import customer, make_request, payload, run_google

pytestmark = pytest.mark.django_db


def _linked_customer():
    user = customer("ada@example.test")
    SocialAccount.objects.create(user=user, provider="google", uid="g-1", extra_data={})
    return user


def test_plain_google_login_is_not_fresh_authentication():
    _linked_customer()
    request = make_request()  # anonymous: a plain login
    run_google(request, payload())
    assert "_auth_user_id" in request.session
    assert "nr_auth" not in request.session


def test_new_google_signup_is_not_fresh_authentication():
    request = make_request()
    run_google(request, payload("new@example.test", sub="g-9"))
    assert "nr_auth" not in request.session


def test_recent_auth_time_claim_is_fresh():
    _linked_customer()
    request = make_request()
    run_google(request, {**payload(), "auth_time": int(time.time()) - 20})
    assert reauth.is_fresh(request)


def test_stale_auth_time_claim_is_not_fresh_even_on_reauthentication(settings):
    user = _linked_customer()
    request = make_request(user=user)  # already signed in: a reauthentication round trip
    stale = int(time.time()) - settings.CUSTOMER_REAUTH_SECONDS - 600
    run_google(request, {**payload(), "auth_time": stale})
    assert "nr_auth" not in request.session


def test_future_auth_time_claim_is_not_fresh():
    _linked_customer()
    request = make_request()
    run_google(request, {**payload(), "auth_time": int(time.time()) + 3600})
    assert "nr_auth" not in request.session


def test_reauthentication_round_trip_without_auth_time_is_fresh():
    """Google documents `auth_time` only on request: the reauthenticate round trip of an
    already signed-in customer (forced consent screen) is the accepted fallback."""
    user = _linked_customer()
    request = make_request(user=user)
    request.session.pop("nr_auth", None)
    run_google(request, payload())
    assert reauth.is_fresh(request)


def test_auth_time_is_never_stored():
    _linked_customer()
    run_google(make_request(), {**payload(), "auth_time": int(time.time())})
    assert SocialAccount.objects.get(uid="g-1").extra_data == {
        "email": "ada@example.test",
        "email_verified": True,
    }
    assert User.objects.count() == 1


def test_confirm_page_asks_google_for_max_age_zero():
    from pathlib import Path

    html = Path("templates/storefront/account/confirm.html").read_text(encoding="utf-8")
    assert "auth_params='max_age=0'" in html  # the tag url-encodes it into the query


# --- password notices (M3 d) -------------------------------------------------------------------


def _send(signal, user):
    signal.send(sender=User, request=make_request(user=user), user=user)


def test_password_set_mails_the_customer(mailoutbox):
    from allauth.account.signals import password_set

    user = _linked_customer()
    User.objects.filter(pk=user.pk).update(language="en")
    user.refresh_from_db()
    _send(password_set, user)
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.to == ["ada@example.test"]
    assert mail.subject == "A password was added to your NR Gift Shop account"
    assert "contact the shop" in mail.body


def test_password_changed_mails_the_customer_in_italian(mailoutbox):
    from allauth.account.signals import password_changed

    user = _linked_customer()
    _send(password_changed, user)
    assert len(mailoutbox) == 1
    assert mailoutbox[0].subject == "La password del tuo account NR Gift Shop e stata cambiata"


def test_staff_password_change_sends_no_customer_notice(mailoutbox, make_user):
    from allauth.account.signals import password_changed

    _send(password_changed, make_user("s@example.test", "staff"))
    assert mailoutbox == []
