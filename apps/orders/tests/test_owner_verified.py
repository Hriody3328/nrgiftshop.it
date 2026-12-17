"""`owner_grant_verified` (plan-008 F19, T58) and the `reason` of `grant_verified`."""

import pytest
from django.utils import timezone

from apps.accounts.models import CustomerProfile
from apps.accounts.selectors import CustomerLevel, level_of
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders.errors import PermissionDeniedError, ValidationFailed
from apps.orders.services.verified import owner_grant_verified, owner_revoke_verified
from apps.orders.tests.svc import make_customer

pytestmark = pytest.mark.django_db


def flag(user) -> bool:
    return CustomerProfile.objects.get(user=user).verified


def test_owner_grants_with_a_logged_reason_and_one_mail(owner):
    user = make_customer()
    assert owner_grant_verified(user.pk, actor=owner, reason="  known family ") is True
    assert flag(user)
    row = ActivityLog.objects.get(action="customer.verified_granted")
    assert row.actor_id == owner.pk
    assert row.data == {"source": "owner", "reason": "known family"}
    mail = NotificationOutbox.objects.get(template="customer_verified")
    assert mail.dedupe_key == f"customer-verified-{user.pk}-owner-{row.pk}"


def test_a_second_grant_changes_nothing_and_sends_no_mail(owner):
    user = make_customer()
    owner_grant_verified(user.pk, actor=owner, reason="x")
    assert owner_grant_verified(user.pk, actor=owner, reason="x") is False
    assert NotificationOutbox.objects.filter(template="customer_verified").count() == 1
    assert ActivityLog.objects.filter(action="customer.verified_granted").count() == 1


def test_grant_again_after_a_removal_sends_a_new_mail(owner):
    user = make_customer()
    owner_grant_verified(user.pk, actor=owner, reason="x")
    owner_revoke_verified(user.pk, actor=owner, reason="y")
    assert owner_grant_verified(user.pk, actor=owner, reason="z") is True
    assert NotificationOutbox.objects.filter(template="customer_verified").count() == 2


def test_the_reason_is_cut_to_200(owner):
    user = make_customer()
    owner_grant_verified(user.pk, actor=owner, reason="r" * 500)
    assert len(ActivityLog.objects.get(action="customer.verified_granted").data["reason"]) == 200


def test_staff_and_customers_are_refused(staff, customer):
    user = make_customer()
    with pytest.raises(PermissionDeniedError):
        owner_grant_verified(user.pk, actor=staff, reason="x")
    with pytest.raises(PermissionDeniedError):
        owner_grant_verified(user.pk, actor=customer, reason="x")
    assert not flag(user)
    assert not NotificationOutbox.objects.exists()


def test_a_reason_is_required(owner):
    user = make_customer()
    with pytest.raises(ValidationFailed):
        owner_grant_verified(user.pk, actor=owner, reason="   ")
    assert not flag(user)


def test_the_target_must_be_an_active_customer(owner, staff):
    with pytest.raises(ValidationFailed):
        owner_grant_verified(staff.pk, actor=owner, reason="x")
    with pytest.raises(ValidationFailed):
        owner_grant_verified(0, actor=owner, reason="x")
    inactive = make_customer()
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    with pytest.raises(ValidationFailed):
        owner_grant_verified(inactive.pk, actor=owner, reason="x")
    erased = make_customer()
    erased.is_active = False
    erased.erased_at = timezone.now()
    erased.save(update_fields=["is_active", "erased_at"])
    with pytest.raises(ValidationFailed):
        owner_grant_verified(erased.pk, actor=owner, reason="x")
    assert not NotificationOutbox.objects.exists()


def test_a_demoted_owner_is_refused(owner):
    """The actor's role is re-read from the database."""
    user = make_customer()
    stale = type(owner).objects.get(pk=owner.pk)
    type(owner).objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
    with pytest.raises(PermissionDeniedError):
        owner_grant_verified(user.pk, actor=stale, reason="x")


def test_level_of_is_pure():
    assert level_of(complete=False, verified=True) == CustomerLevel.GUEST
    assert level_of(complete=True, verified=False) == CustomerLevel.REGISTERED
    assert level_of(complete=True, verified=True) == CustomerLevel.VERIFIED
