"""plan-007 T02: Address constraints live in the database."""

import pytest
from django.db import DataError, IntegrityError, transaction

from apps.accounts.models import Address

pytestmark = pytest.mark.django_db

VALID = {
    "recipient_name": "Maria Rossi",
    "street": "Via Roma 1",
    "cap": "50100",
    "city": "Firenze",
    "province": "FI",
}


def _make(user, **kw):
    return Address.objects.create(user=user, **{**VALID, **kw})


def test_second_default_for_one_user_is_refused(customer):
    _make(customer, is_default=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        _make(customer, is_default=True)


def test_many_non_default_and_defaults_of_other_users_are_fine(customer, make_user):
    _make(customer, is_default=True)
    _make(customer)
    _make(customer)
    other = make_user("other@example.test", "customer")
    _make(other, is_default=True)
    assert Address.objects.count() == 4


@pytest.mark.parametrize(
    "field,value",
    [
        ("cap", "5010"),
        ("cap", "5010a"),
        ("cap", "501000"),
        ("province", "f"),
        ("province", "FIR"),
        ("province", "F1"),
        ("recipient_name", ""),
        ("street", ""),
        ("city", ""),
    ],
)
def test_bad_values_are_refused_by_the_database(customer, field, value):
    # Too long for the column -> DataError; otherwise the CHECK -> IntegrityError.
    with pytest.raises((IntegrityError, DataError)), transaction.atomic():
        _make(customer, **{field: value})


def test_sizes_mirror_the_order_snapshot():
    # Order.addr_* sizes (accounts must not import orders; a test in orders may cross-check).
    expected = {
        "recipient_name": 150,
        "street": 150,
        "cap": 5,
        "city": 80,
        "province": 2,
        "phone": 30,
        "notes": 300,
    }
    for name, size in expected.items():
        assert Address._meta.get_field(name).max_length == size


def test_str_has_no_address_text(customer):
    assert "Roma" not in str(_make(customer))
