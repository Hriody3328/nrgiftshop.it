"""Owner and staff are spoken to in English; customers keep their own language (2026-12-21)."""

import pytest

from apps.accounts.language import STAFF_LANGUAGE, is_staff_role, language_of
from apps.accounts.models import User

pytestmark = pytest.mark.django_db


def test_staff_language_constant_is_english():
    assert STAFF_LANGUAGE == "en"


@pytest.mark.parametrize("role", ["owner", "staff"])
def test_language_of_staff_roles_is_english_whatever_is_stored(make_user, role):
    user = make_user(f"{role}@example.test", role)
    User.objects.filter(pk=user.pk).update(language="it")
    user.refresh_from_db()
    assert user.language == "it"
    assert is_staff_role(user) is True
    assert language_of(user) == "en"


@pytest.mark.parametrize("stored", ["it", "en"])
def test_language_of_a_customer_is_their_own_language(make_user, stored):
    user = make_user("cust@example.test", "customer")
    User.objects.filter(pk=user.pk).update(language=stored)
    user.refresh_from_db()
    assert is_staff_role(user) is False
    assert language_of(user) == stored


def test_language_of_customer_without_a_stored_language_falls_back_to_italian(make_user):
    user = make_user("cust@example.test", "customer")
    user.language = ""
    assert language_of(user) == "it"
