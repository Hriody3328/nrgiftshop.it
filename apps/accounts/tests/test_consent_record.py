"""plan-007 T09 / T11: consent records are append-only; the erased user is inactive."""

import pytest
from django.db import IntegrityError, InternalError, connection, transaction
from django.utils import timezone

from apps.accounts import customer_services
from apps.accounts.models import ConsentRecord, User

pytestmark = pytest.mark.django_db


def _consent(user) -> ConsentRecord:
    return ConsentRecord.objects.create(
        user=user, kind="newsletter", granted=True, version="v1", source="settings"
    )


def test_update_and_delete_are_refused(customer):
    row = _consent(customer)
    with pytest.raises(IntegrityError), transaction.atomic():
        ConsentRecord.objects.filter(pk=row.pk).update(granted=False)
    with pytest.raises(IntegrityError), transaction.atomic():
        row.delete()
    with (
        pytest.raises((IntegrityError, InternalError)),
        transaction.atomic(),
        connection.cursor() as cur,
    ):
        cur.execute("DELETE FROM accounts_consentrecord")
    assert ConsentRecord.objects.filter(pk=row.pk, granted=True).exists()


def test_the_user_cannot_be_deleted_while_consents_exist(customer):
    _consent(customer)
    with pytest.raises(Exception):  # noqa: B017  (ProtectedError)
        customer.delete()


def test_set_newsletter_writes_profile_and_one_record_per_change(customer):
    assert customer_services.set_newsletter(customer, True) is True
    assert customer_services.set_newsletter(customer, True) is False  # no second record
    assert customer_services.set_newsletter(customer, False) is True
    rows = list(ConsentRecord.objects.filter(user=customer, kind="newsletter").order_by("id"))
    assert [r.granted for r in rows] == [True, False]
    assert {r.source for r in rows} == {"settings"}
    customer.customer_profile.refresh_from_db()
    assert customer.customer_profile.newsletter_opt_in is False
    assert customer.customer_profile.newsletter_changed_at is not None


def test_erased_user_must_be_inactive(customer):
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=customer.pk).update(erased_at=timezone.now())
    User.objects.filter(pk=customer.pk).update(erased_at=timezone.now(), is_active=False)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=customer.pk).update(is_active=True)
