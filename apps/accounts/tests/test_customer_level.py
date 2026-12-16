"""plan-005 V5/V30: customer_level, grant_verified, revoke_verified."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import IntegrityError, transaction

from apps.accounts import selectors, services
from apps.accounts.models import Address, CustomerProfile, User
from apps.audit.models import ActivityLog

pytestmark = pytest.mark.django_db


@pytest.fixture
def customer(make_user) -> User:
    user = make_user("shopper@example.test", "customer")
    user.full_name = "Maria Rossi"
    user.save(update_fields=["full_name"])
    return user


def _profile(user: User, **kw) -> CustomerProfile:
    return CustomerProfile.objects.update_or_create(user=user, defaults=kw)[0]


def _address(user: User, **kw) -> Address:
    values = {
        "recipient_name": "Maria Rossi",
        "street": "Via Roma 1",
        "cap": "50100",
        "city": "Firenze",
        "province": "FI",
        "is_default": True,
    }
    return Address.objects.create(user=user, **{**values, **kw})


def test_nobody_and_anonymous_are_guests():
    assert selectors.customer_level(None) == "guest"
    assert selectors.customer_level(AnonymousUser()) == "guest"  # type: ignore[arg-type]


@pytest.mark.parametrize("role", ["owner", "staff"])
def test_portal_users_are_guests_even_with_a_complete_profile(make_user, role):
    user = make_user(f"{role}@example.test", role)
    user.full_name = "Full Name"
    user.save(update_fields=["full_name"])
    _profile(
        user,
        phone="+39 333 1234567",
        verified=True,
        verified_at="2026-01-01T00:00Z",
        verified_source="owner",
    )
    assert selectors.customer_level(user) == "guest"


def test_customer_without_profile_or_mobile_or_name_is_a_guest(customer):
    assert selectors.customer_level(customer) == "guest"  # no profile
    _profile(customer, phone="")
    assert selectors.customer_level(customer) == "guest"  # no mobile
    _profile(customer, phone="   ")
    assert selectors.customer_level(customer) == "guest"
    _profile(customer, phone="+39 333 1234567")
    _address(customer)
    User.objects.filter(pk=customer.pk).update(full_name=" ")
    customer.refresh_from_db()
    assert selectors.customer_level(customer) == "guest"  # no name


def test_customer_without_an_address_is_a_guest(customer):
    _profile(customer, phone="+39 333 1234567")
    assert selectors.customer_level(customer) == "guest"
    _address(customer)
    assert selectors.customer_level(customer) == "registered"


def test_profile_status_lists_what_is_missing(customer, make_user):
    User.objects.filter(pk=customer.pk).update(full_name="")
    customer.refresh_from_db()
    assert selectors.profile_status(customer) == ("guest", ("name", "phone", "address"), False)
    _profile(
        customer,
        phone="+393331234567",
        verified=True,
        verified_at="2026-01-01T00:00Z",
        verified_source="owner",
    )
    # Verified with a missing item is still a guest for checkout, but `verified` is reported.
    assert selectors.profile_status(customer) == ("guest", ("name", "address"), True)
    staff = make_user("st@example.test", "staff")
    assert selectors.profile_status(staff) == ("guest", (), False)
    assert selectors.profile_status(None) == ("guest", (), False)


def test_customer_level_uses_at_most_two_queries(customer, django_assert_max_num_queries):
    _profile(customer, phone="+393331234567")
    _address(customer)
    with django_assert_max_num_queries(2):
        assert selectors.customer_level(customer) == "registered"


def test_erased_customer_is_a_guest(customer):
    _profile(customer, phone="+393331234567")
    _address(customer)
    User.objects.filter(pk=customer.pk).update(is_active=False, erased_at="2026-01-01T00:00Z")
    customer.refresh_from_db()
    assert selectors.customer_level(customer) == "guest"


def test_registered_and_verified(customer):
    _profile(customer, phone="+39 333 1234567")
    _address(customer)
    assert selectors.customer_level(customer) == "registered"
    assert services.grant_verified(customer, "owner", actor=services.SYSTEM) is True
    assert selectors.customer_level(customer) == "verified"


def test_inactive_customer_is_a_guest(customer):
    _profile(customer, phone="+39 333 1234567")
    _address(customer)
    User.objects.filter(pk=customer.pk).update(is_active=False)
    customer.refresh_from_db()
    assert selectors.customer_level(customer) == "guest"


def test_grant_is_idempotent_and_logged_once(customer):
    assert services.grant_verified(customer, "delivery") is True
    first = CustomerProfile.objects.get(user=customer)
    assert (first.verified, first.verified_source) == (True, "delivery")
    assert first.verified_at is not None
    assert (
        services.grant_verified(customer, "owner", actor=services.SYSTEM) is False
    )  # already verified
    again = CustomerProfile.objects.get(user=customer)
    assert (again.verified_source, again.verified_at) == ("delivery", first.verified_at)
    logs = ActivityLog.objects.filter(action="customer.verified_granted")
    assert logs.count() == 1 and logs.get().data == {"source": "delivery"}


def test_grant_creates_the_profile_and_refuses_unknown_source(customer):
    assert not CustomerProfile.objects.filter(user=customer).exists()
    services.grant_verified(customer, "owner", actor=services.SYSTEM)
    assert CustomerProfile.objects.filter(user=customer).count() == 1
    with pytest.raises(ValueError):
        services.grant_verified(customer, "magic")


def test_only_active_customers_can_be_verified(make_user):
    staff = make_user("s@example.test", "staff")
    assert services.grant_verified(staff, "owner", actor=services.SYSTEM) is False
    assert not CustomerProfile.objects.filter(user=staff).exists()


def test_revoke_is_idempotent_and_logged_once(customer):
    assert services.revoke_verified(customer, "reversal") is False  # nothing to revoke
    services.grant_verified(customer, "delivery")
    assert services.revoke_verified(customer, "delivery refused") is True
    profile = CustomerProfile.objects.get(user=customer)
    assert (profile.verified, profile.verified_at, profile.verified_source) == (False, None, "")
    assert services.revoke_verified(customer, "again") is False
    logs = ActivityLog.objects.filter(action="customer.verified_revoked")
    assert logs.count() == 1 and logs.get().data == {"reason": "delivery refused"}


def test_profile_check_verified_needs_a_source(customer):
    with pytest.raises(IntegrityError), transaction.atomic():
        CustomerProfile.objects.create(user=customer, verified=True)


def test_profile_is_one_to_one(customer):
    CustomerProfile.objects.create(user=customer)
    with pytest.raises(IntegrityError), transaction.atomic():
        CustomerProfile.objects.create(user=customer)


def test_owner_source_needs_an_owner_actor(customer, make_user):
    staff = make_user("s9@example.test", "staff")
    for actor in (None, staff, customer):
        with pytest.raises(services.NotAllowedError):
            services.grant_verified(customer, "owner", actor=actor)
    assert not CustomerProfile.objects.filter(user=customer, verified=True).exists()
    owner = make_user("o9@example.test", "owner")
    assert services.grant_verified(customer, "owner", actor=owner) is True
    User.objects.filter(pk=owner.pk).update(is_active=False)  # a deactivated owner is refused
    other = make_user("c9@example.test", "customer")
    with pytest.raises(services.NotAllowedError):
        services.grant_verified(other, "owner", actor=owner)


def test_owner_grant_logs_the_actor(customer, make_user):
    owner = make_user("o10@example.test", "owner")
    assert services.grant_verified(customer, "owner", actor=owner) is True
    row = ActivityLog.objects.get(action="customer.verified_granted")
    assert row.actor_id == owner.pk and row.data == {"source": "owner"}


def test_system_and_delivery_grants_log_no_actor(customer, make_user):
    other = make_user("c11@example.test", "customer")
    services.grant_verified(customer, "owner", actor=services.SYSTEM)
    services.grant_verified(other, "delivery")
    assert set(
        ActivityLog.objects.filter(action="customer.verified_granted").values_list(
            "actor_id", flat=True
        )
    ) == {None}


def test_revoke_logs_the_optional_actor(customer, make_user):
    owner = make_user("o12@example.test", "owner")
    services.grant_verified(customer, "delivery")
    assert services.revoke_verified(customer, "by hand", actor=owner) is True
    row = ActivityLog.objects.get(action="customer.verified_revoked")
    assert row.actor_id == owner.pk
