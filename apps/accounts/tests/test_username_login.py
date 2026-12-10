"""Sign in with the email or the optional username (both ignore letter case)."""

from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.urls import reverse

from apps.accounts import services
from apps.accounts.models import User

PW = "pw-Str0ng!pass"


def _login(client, login: str, password: str = PW):
    return client.post(reverse("account_login"), {"login": login, "password": password})


@pytest.mark.django_db
@pytest.mark.parametrize(
    "login", ["shopadmin", "ShopAdmin", "SHOPADMIN", "boss@example.it", "Boss@Example.IT"]
)
def test_owner_signs_in_with_username_or_email(client, login):
    services.create_owner("boss@example.it", PW, force=True, username="ShopAdmin")
    response = _login(client, login)
    assert response.status_code == 302
    assert client.get(reverse("portal:home")).status_code == 200


@pytest.mark.django_db
def test_wrong_password_or_unknown_username_fails(client):
    services.create_staff("s@example.it", PW, username="anna")
    assert _login(client, "anna", "nope-wrong-1").status_code == 200
    assert _login(client, "nobody").status_code == 200
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_inactive_user_cannot_sign_in_with_username(client):
    user = services.create_staff("s@example.it", PW, username="anna")
    services.deactivate_user(user)
    _login(client, "anna")
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_username_is_optional_and_unique_ignoring_case():
    services.create_staff("a@example.it", PW)
    services.create_staff("b@example.it", PW)  # two users without a username are fine
    services.create_staff("c@example.it", PW, username="Marco")
    with pytest.raises(services.DuplicateUsernameError):
        services.create_staff("d@example.it", PW, username="marco")
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(email="e@example.it", username="MARCO")


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["a@b", "ab", "-start", "with space", "x" * 31, "àccento"])
def test_username_format_is_checked(bad):
    with pytest.raises(ValidationError):
        services.create_staff("a@example.it", PW, username=bad)
    assert not User.objects.exists()


@pytest.mark.django_db
def test_set_username_sets_changes_and_clears(make_user):
    anna = make_user("anna@example.it", "staff")
    other = make_user("o@example.it", "staff")
    services.set_username(anna, "anna.r")
    assert User.objects.get(pk=anna.pk).username == "anna.r"
    with pytest.raises(services.DuplicateUsernameError):
        services.set_username(other, "ANNA.R")
    services.set_username(anna, "anna.r")  # same user, same name: fine
    services.set_username(anna, "")
    assert User.objects.get(pk=anna.pk).username is None
    from apps.audit.models import ActivityLog

    assert ActivityLog.objects.filter(action="user.username_set").count() == 3


@pytest.mark.django_db
def test_create_owner_command_takes_a_username():
    call_command(
        "create_owner", email="a@example.it", password=PW, username="capo", stdout=StringIO()
    )
    assert User.objects.get().username == "capo"
    with pytest.raises(CommandError, match="already exists"):
        call_command(
            "create_owner",
            email="b@example.it",
            password=PW,
            username="CAPO",
            force=True,
            stdout=StringIO(),
        )


@pytest.mark.django_db
def test_login_box_says_email_or_username(client):
    html = client.get(reverse("account_login"), HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert 'autocomplete="username"' in html
    assert "Email o nome utente" in html or "Email or username" in html
