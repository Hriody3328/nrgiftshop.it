"""`owner_revoke_verified` (plan-008 F15, T19)."""

import pytest
from django.utils import timezone

from apps.accounts.models import CustomerProfile
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders.errors import PermissionDeniedError, ValidationFailed
from apps.orders.services.verified import owner_revoke_verified
from apps.orders.tests.svc import make_customer

pytestmark = pytest.mark.django_db


def verified(user) -> bool:
    return CustomerProfile.objects.get(user=user).verified


def test_owner_removes_verified_with_a_logged_reason_and_no_mail(owner):
    user = make_customer(verified=True)
    assert verified(user)
    assert owner_revoke_verified(user.pk, actor=owner, reason="  chargeback pattern ") is True
    assert not verified(user)
    row = ActivityLog.objects.get(action="customer.verified_revoked")
    assert row.actor_id == owner.pk and row.data == {"reason": "chargeback pattern"}
    assert not NotificationOutbox.objects.exists()


def test_a_second_call_changes_nothing(owner):
    user = make_customer(verified=True)
    owner_revoke_verified(user.pk, actor=owner, reason="x")
    assert owner_revoke_verified(user.pk, actor=owner, reason="x") is False


def test_the_reason_is_cut_to_200(owner):
    user = make_customer(verified=True)
    owner_revoke_verified(user.pk, actor=owner, reason="r" * 500)
    assert len(ActivityLog.objects.get(action="customer.verified_revoked").data["reason"]) == 200


def test_staff_and_customers_are_refused(staff, customer):
    user = make_customer(verified=True)
    with pytest.raises(PermissionDeniedError):
        owner_revoke_verified(user.pk, actor=staff, reason="x")
    with pytest.raises(PermissionDeniedError):
        owner_revoke_verified(user.pk, actor=customer, reason="x")
    assert verified(user)


def test_a_reason_is_required(owner):
    user = make_customer(verified=True)
    with pytest.raises(ValidationFailed):
        owner_revoke_verified(user.pk, actor=owner, reason="   ")
    assert verified(user)


def test_the_target_must_be_an_active_customer(owner, staff):
    with pytest.raises(ValidationFailed):
        owner_revoke_verified(staff.pk, actor=owner, reason="x")
    with pytest.raises(ValidationFailed):
        owner_revoke_verified(0, actor=owner, reason="x")
    inactive = make_customer(verified=True)
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    with pytest.raises(ValidationFailed):
        owner_revoke_verified(inactive.pk, actor=owner, reason="x")
    erased = make_customer(verified=True)
    erased.is_active = False
    erased.erased_at = timezone.now()
    erased.save(update_fields=["is_active", "erased_at"])
    with pytest.raises(ValidationFailed):
        owner_revoke_verified(erased.pk, actor=owner, reason="x")
