import pytest
from django.db import IntegrityError, transaction

from apps.content.models import ContactMessage

pytestmark = pytest.mark.django_db


def _make(**over) -> ContactMessage:
    data = {
        "name": "Mario",
        "email": "m@example.test",
        "message": "0123456789",
        "language": "it",
        "privacy_version": "v0",
    }
    return ContactMessage.objects.create(**{**data, **over})


def test_valid_row_saves():
    assert _make().pk


@pytest.mark.parametrize(
    "over",
    [
        {"name": ""},
        {"name": "   "},
        {"message": "123456789"},
        {"message": "x" * 2001},
        {"language": "fr"},
    ],
)
def test_db_checks_refuse_bad_rows(over):
    with pytest.raises(IntegrityError), transaction.atomic():
        _make(**over)


def test_message_bounds_are_accepted():
    _make(message="x" * 10)
    _make(message="x" * 2000)


def test_created_at_is_indexed():
    names = [i.name for i in ContactMessage._meta.indexes]
    assert "content_cm_created" in names


def test_not_in_admin():
    from django.contrib import admin

    assert ContactMessage not in admin.site._registry
