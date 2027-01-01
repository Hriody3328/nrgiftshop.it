"""Google sign-in for customers (plan-007 T15-T21): the adapter runs through allauth's own
`complete_social_login`, so every hook is exercised in the order allauth calls it."""

import pytest
from allauth.account.models import EmailAddress
from allauth.core import context
from allauth.socialaccount.adapter import get_adapter
from allauth.socialaccount.helpers import complete_social_login
from allauth.socialaccount.models import SocialAccount, SocialToken
from django.contrib.auth import login
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.models import ConsentRecord, CustomerProfile, Role, User
from apps.audit.models import ActivityLog

pytestmark = pytest.mark.django_db

PW = "pw-Str0ng!pass"


def shop(name, lang="it"):
    """The real storefront URL of a route name in one language."""
    with translation.override(lang):
        return reverse(f"storefront:{name}")


def payload(email="ada@example.test", sub="g-1", verified=True, name="Ada Lovelace"):
    return {
        "sub": sub,
        "email": email,
        "email_verified": verified,
        "name": name,
        "given_name": "Ada",
        "family_name": "Lovelace",
        "picture": "https://lh3.example.test/photo.jpg",
        "locale": "en",
    }


def make_request(user=None, lang=None):
    request = RequestFactory().get("/accounts/google/login/callback/")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    MessageMiddleware(lambda r: HttpResponse()).process_request(request)
    request.user = AnonymousUser()
    if user is not None:
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    if lang:
        request.session["nr_lang"] = lang
    request.session.save()
    return request


def run_google(request, data, process="login"):
    """What the Google callback view does after the token exchange."""
    with context.request_context(request):
        provider = get_adapter().get_provider(request, "google")
        sociallogin = provider.sociallogin_from_response(request, data)
        sociallogin.state = {"process": process}
        return complete_social_login(request, sociallogin)


def customer(email="ada@example.test", password=PW, verified_email=True):
    user = User.objects.create_user(email, password, role="customer", full_name="Ada")
    if verified_email:
        EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


def reasons():
    return list(
        ActivityLog.objects.filter(action="customer.login_refused")
        .order_by("id")
        .values_list("data", flat=True)
    )


def assert_refused(response, reason):
    assert response.status_code == 302
    assert response["Location"] == shop("login")
    assert reasons()[-1] == {"reason": reason}  # the code only: no email, no name (S10)


def test_t15_new_google_user_is_a_complete_customer():
    request = make_request(lang="en")
    response = run_google(request, payload())
    assert response.status_code == 302
    assert response["Location"] == shop("account_profile", "en") + "?welcome=1"
    user = User.objects.get(email="ada@example.test")
    assert (user.role, user.is_staff, user.is_active) == (Role.CUSTOMER, False, True)
    assert user.full_name == "Ada Lovelace"
    assert user.language == "en"
    assert not user.has_usable_password()
    assert CustomerProfile.objects.filter(user=user).exists()
    consent = ConsentRecord.objects.get(user=user)
    assert (consent.kind, consent.source) == ("privacy_ack", "google_signup")
    address = EmailAddress.objects.get(user=user)
    assert (address.email, address.verified, address.primary) == ("ada@example.test", True, True)
    account = SocialAccount.objects.get(user=user)
    assert account.extra_data == {"email": "ada@example.test", "email_verified": True}
    assert not SocialToken.objects.exists()
    assert request.session["_auth_user_id"] == str(user.pk)
    assert "nr_auth" not in request.session  # a plain Google login is no fresh auth (M3)


def test_t15_language_defaults_to_the_site_language():
    run_google(make_request(), payload())
    assert User.objects.get().language == "it"


def test_t15b_two_google_signups_coexist_with_null_username_and_login_again():
    for n in (1, 2):
        response = run_google(make_request(), payload(f"u{n}@example.test", sub=f"g-{n}"))
        assert response.status_code == 302
    assert list(User.objects.order_by("id").values_list("username", flat=True)) == [None, None]
    # An existing login: no new user, the stored extra_data stays trimmed.
    SocialAccount.objects.filter(uid="g-1").update(extra_data={"full": "payload"})
    response = run_google(make_request(lang="it"), payload("u1@example.test", sub="g-1"))
    assert response["Location"] == shop("account")
    assert User.objects.count() == 2
    assert SocialAccount.objects.get(uid="g-1").extra_data == {
        "email": "u1@example.test",
        "email_verified": True,
    }


def test_t15c_connect_and_redirect_process_are_refused():
    for process in ("connect", "redirect"):
        response = run_google(make_request(), payload(), process=process)
        assert_refused(response, "process_refused")
    assert not User.objects.exists()
    assert not SocialAccount.objects.exists()


def test_t15c_disabled_accounts_refuse_and_extra_data_is_trimmed_even_then(settings):
    user = customer()
    SocialAccount.objects.create(
        user=user, provider="google", uid="g-1", extra_data={"sub": "g-1", "picture": "x"}
    )
    settings.CUSTOMER_ACCOUNTS_ENABLED = False
    response = run_google(make_request(), payload())
    assert_refused(response, "disabled")
    assert SocialAccount.objects.get().extra_data == {
        "email": "ada@example.test",
        "email_verified": True,
    }


def test_t15c_logged_in_customer_confirms_with_their_own_google_account():
    user = customer()
    request = make_request(user=user)
    response = run_google(request, payload())
    assert response.status_code == 302 and response["Location"] != shop("login")
    assert SocialAccount.objects.filter(user=user, uid="g-1").exists()
    assert EmailAddress.objects.get(user=user).verified
    assert request.session["_auth_user_id"] == str(user.pk)


def test_t15c_connect_wipes_a_password_when_no_email_was_ever_verified():
    user = customer(verified_email=False)
    assert user.has_usable_password()
    run_google(make_request(), payload())
    user.refresh_from_db()
    assert not user.has_usable_password()
    assert EmailAddress.objects.get(user=user).verified


def test_t18_existing_password_customer_is_connected_and_logged_in():
    user = customer()
    request = make_request()
    response = run_google(request, payload())
    assert response["Location"] == shop("account")
    assert request.session["_auth_user_id"] == str(user.pk)
    assert SocialAccount.objects.filter(user=user, provider="google").count() == 1
    user.refresh_from_db()
    assert user.has_usable_password()  # a verified address existed: the password stays
    assert User.objects.count() == 1


def test_t18_a_customer_with_another_google_account_is_refused():
    user = customer()
    SocialAccount.objects.create(user=user, provider="google", uid="g-other", extra_data={})
    response = run_google(make_request(), payload(sub="g-new"))
    assert_refused(response, "other_google")
    assert SocialAccount.objects.count() == 1


@pytest.mark.parametrize("role", ["owner", "staff"])
def test_t16_a_staff_email_is_refused_and_the_staff_session_is_untouched(make_user, role):
    staff = make_user("boss@example.test", role)
    response = run_google(make_request(), payload("Boss@Example.test"))
    assert_refused(response, "staff_email")
    assert not SocialAccount.objects.exists()
    assert User.objects.count() == 1
    assert "boss@example.test" not in str(reasons())
    # Logged in as that staff user: the refusal keeps the session.
    request = make_request(user=staff)
    response = run_google(request, payload("boss@example.test", sub="g-9"))
    assert_refused(response, "staff_email")
    assert request.session["_auth_user_id"] == str(staff.pk)


def test_t16_a_google_account_linked_to_a_staff_user_is_refused(make_user):
    staff = make_user("boss@example.test", "staff")
    SocialAccount.objects.create(user=staff, provider="google", uid="g-1", extra_data={})
    response = run_google(make_request(), payload("boss@example.test"))
    assert_refused(response, "not_customer")


def test_t17_an_unverified_google_email_is_refused():
    response = run_google(make_request(), payload(verified=False))
    assert_refused(response, "email_unverified")
    assert not User.objects.exists() and not SocialAccount.objects.exists()


def test_t19_a_logged_in_customer_cannot_switch_to_another_google_account():
    mine = customer("me@example.test")
    other = customer("other@example.test")
    SocialAccount.objects.create(user=other, provider="google", uid="g-other", extra_data={})
    request = make_request(user=mine)
    response = run_google(request, payload("other@example.test", sub="g-other"))
    assert_refused(response, "switch_refused")
    assert request.session["_auth_user_id"] == str(mine.pk)
    # A brand new Google account while logged in is refused too.
    response = run_google(request, payload("new@example.test", sub="g-new"))
    assert_refused(response, "switch_refused")
    assert not User.objects.filter(email="new@example.test").exists()


def test_t19_the_same_account_reauthenticates_with_a_fresh_stamp():
    user = customer()
    SocialAccount.objects.create(user=user, provider="google", uid="g-1", extra_data={})
    request = make_request(user=user)
    request.session["nr_auth"] = {"uid": user.pk, "at": int(timezone.now().timestamp()) - 3000}
    response = run_google(request, payload())
    assert response["Location"] == shop("account")
    assert request.session["_auth_user_id"] == str(user.pk)
    assert request.session["nr_auth"]["at"] > int(timezone.now().timestamp()) - 10


def test_t20_inactive_and_erased_customers_are_refused():
    user = customer()
    user.is_active = False
    user.save(update_fields=["is_active"])
    assert_refused(run_google(make_request(), payload()), "inactive")
    SocialAccount.objects.create(user=user, provider="google", uid="g-1", extra_data={})
    assert_refused(run_google(make_request(), payload()), "not_customer")
    user.erased_at = timezone.now()
    user.save(update_fields=["erased_at"])
    assert_refused(run_google(make_request(), payload()), "not_customer")


def test_t21_paused_signups_close_new_accounts_but_existing_ones_log_in(settings):
    settings.CUSTOMER_SIGNUP_OPEN = False
    response = run_google(make_request(), payload("new@example.test", sub="g-new"))
    assert response.status_code == 200  # the "signup closed" page
    assert not User.objects.exists()
    user = customer()
    SocialAccount.objects.create(user=user, provider="google", uid="g-1", extra_data={})
    response = run_google(make_request(), payload())
    assert response.status_code == 302 and response["Location"] != shop("login")


def test_the_error_hook_logs_the_code_only():
    adapter = get_adapter()
    adapter.on_authentication_error(make_request(), None, error="denied", exception=Exception("e"))
    row = ActivityLog.objects.get(action="customer.google_error")
    assert row.data == {"code": "denied"}


def test_the_token_library_of_the_google_callback_is_installed():
    """allauth imports PyJWT only inside the callback: without the `socialaccount` extra every
    Google log in ended in a 500 (customer check 2027-01-01)."""
    import importlib

    assert importlib.import_module("allauth.socialaccount.internal.jwtkit")
    assert importlib.import_module("jwt")
