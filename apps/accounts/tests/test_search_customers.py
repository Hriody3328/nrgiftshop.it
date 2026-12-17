"""T16: `search_customers` (customers only, active, not erased, at most `limit`)."""

import pytest
from django.utils import timezone

from apps.accounts.models import CustomerProfile, User
from apps.accounts.selectors import search_customers

pytestmark = pytest.mark.django_db


def _customer(email, name="", phone="", **kw) -> User:
    user = User.objects.create_user(email, "pw-Str0ng!pass", role="customer", full_name=name, **kw)
    if phone:
        CustomerProfile.objects.update_or_create(user=user, defaults={"phone": phone})
    return user


def test_finds_by_email_name_and_phone():
    anna = _customer("anna@example.test", "Anna Verdi", "+39 333 1234567")
    _customer("zed@example.test", "Zed Other")
    assert search_customers("anna@exa") == [anna]
    assert search_customers("VERDI") == [anna]
    assert search_customers("333 1234") == [anna]
    assert search_customers("3331234567") == [anna]
    assert search_customers("nobody") == []
    assert search_customers("  ") == []


def test_only_active_non_erased_customers():
    ok = _customer("ok@example.test", "Match Ok")
    _customer("off@example.test", "Match Off", is_active=False)
    erased = _customer("gone@example.test", "Match Gone")
    User.objects.filter(pk=erased.pk).update(is_active=False, erased_at=timezone.now())
    for email, role in (("staff@example.test", "staff"), ("boss@example.test", "owner")):
        User.objects.create_user(email, "pw-Str0ng!pass", role=role, full_name="Match Team")
    assert search_customers("match") == [ok]


def test_limit_and_query_count(django_assert_num_queries):
    for i in range(14):
        _customer(f"bulk{i:02d}@example.test", f"Bulk {i:02d}", f"+39 340 00000{i:02d}")
    with django_assert_num_queries(1):
        rows = search_customers("bulk")
    assert len(rows) == 10
    assert len(search_customers("bulk", limit=3)) == 3
    assert [u.email for u in rows] == sorted(u.email for u in rows)
