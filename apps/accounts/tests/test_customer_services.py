"""plan-007 T03 / T04 / T06 / T12: customer self-service writes."""

import pytest
from django.core.management import CommandError, call_command
from django.test import override_settings

from apps.accounts import customer_services as cs
from apps.accounts import selectors
from apps.accounts.models import Address, ConsentRecord, CustomerProfile, User
from apps.audit.models import ActivityLog

pytestmark = pytest.mark.django_db


def _data(n: int = 1, **kw) -> cs.AddressData:
    values = {
        "recipient_name": f"Maria Rossi {n}",
        "street": f"Via Roma {n}",
        "cap": "50100",
        "city": "Firenze",
        "province": "fi",
    }
    return cs.AddressData(**{**values, **kw})


def test_first_address_is_default_and_later_ones_are_not(customer):
    first = cs.add_address(customer, _data(1))
    second = cs.add_address(customer, _data(2))
    assert first.is_default and not second.is_default
    assert first.province == "FI"  # normalised
    third = cs.add_address(customer, _data(3), make_default=True)
    assert third.is_default
    assert list(
        Address.objects.filter(user=customer, is_default=True).values_list("pk", flat=True)
    ) == [third.pk]


def test_eleventh_address_raises_the_limit(customer):
    for n in range(10):
        cs.add_address(customer, _data(n + 1))
    with pytest.raises(cs.AddressLimit) as exc:
        cs.add_address(customer, _data(11))
    assert exc.value.status == 409
    assert Address.objects.filter(user=customer).count() == 10


def test_invalid_address_reports_field_errors(customer):
    with pytest.raises(cs.InvalidInput) as exc:
        cs.add_address(customer, _data(cap="12", province="Z", street=" "))
    assert set(exc.value.errors) == {"cap", "province", "street"}
    assert not Address.objects.exists()


def test_foreign_or_missing_address_is_not_found(customer, make_user):
    other = make_user("other@example.test", "customer")
    foreign = cs.add_address(other, _data())
    for pk in (foreign.pk, foreign.pk + 999):
        with pytest.raises(cs.AddressNotFound):
            cs.update_address(customer, pk, _data())
        with pytest.raises(cs.AddressNotFound):
            cs.delete_address(customer, pk)
        with pytest.raises(cs.AddressNotFound):
            cs.set_default_address(customer, pk)
    assert Address.objects.get(pk=foreign.pk).is_default


def test_update_changes_fields_and_can_promote(customer):
    a = cs.add_address(customer, _data(1))
    b = cs.add_address(customer, _data(2))
    cs.update_address(customer, b.pk, _data(2, city="Prato", province="PO"), make_default=True)
    a.refresh_from_db()
    b.refresh_from_db()
    assert (b.city, b.province, b.is_default, a.is_default) == ("Prato", "PO", True, False)


def test_deleting_the_default_promotes_the_newest(customer):
    a = cs.add_address(customer, _data(1))
    b = cs.add_address(customer, _data(2))
    c = cs.add_address(customer, _data(3))
    cs.delete_address(customer, a.pk)
    b.refresh_from_db()
    c.refresh_from_db()
    assert c.is_default and not b.is_default


def test_deleting_a_non_default_keeps_the_default(customer):
    a = cs.add_address(customer, _data(1))
    b = cs.add_address(customer, _data(2))
    cs.delete_address(customer, b.pk)
    a.refresh_from_db()
    assert a.is_default


def test_the_last_address_cannot_be_deleted(customer):
    a = cs.add_address(customer, _data())
    with pytest.raises(cs.LastAddress):
        cs.delete_address(customer, a.pk)
    assert Address.objects.filter(pk=a.pk).exists()


def test_set_default_address(customer):
    a = cs.add_address(customer, _data(1))
    b = cs.add_address(customer, _data(2))
    assert cs.set_default_address(customer, b.pk) is True
    assert cs.set_default_address(customer, b.pk) is False
    a.refresh_from_db()
    assert not a.is_default and Address.objects.get(pk=b.pk).is_default


def test_complete_profile_normalises_and_logs_field_names_only(customer):
    changed = cs.complete_profile(
        customer, full_name="  Maria   Rossi ", phone="333 123 4567", first_address=_data()
    )
    assert changed is True
    customer.refresh_from_db()
    assert customer.full_name == "Maria Rossi"
    assert CustomerProfile.objects.get(user=customer).phone == "+393331234567"
    assert selectors.customer_level(customer) == "registered"
    rows = ActivityLog.objects.filter(action__startswith="customer.")
    blob = str([r.data for r in rows]) + str([r.object_id for r in rows])
    for pii in ("Maria", "Rossi", "3331234567", "Via Roma", "Firenze", customer.email):
        assert pii not in blob
    done = ActivityLog.objects.get(action="customer.profile_completed")
    assert done.data == {"fields": ["full_name", "phone", "address"]}
    assert cs.complete_profile(customer, full_name="Maria Rossi", phone="+393331234567") is False


def test_complete_profile_is_all_or_nothing(customer):
    with pytest.raises(cs.InvalidInput) as exc:
        cs.complete_profile(customer, full_name="Maria", phone="055 123456")
    assert "phone" in exc.value.errors
    customer.refresh_from_db()
    assert customer.full_name == ""
    with pytest.raises(cs.InvalidInput):
        cs.complete_profile(
            customer, full_name="Maria", phone="333 1234567", first_address=_data(cap="1")
        )
    customer.refresh_from_db()
    assert customer.full_name == ""  # the name write rolled back with the bad address
    assert not CustomerProfile.objects.filter(user=customer, phone__gt="").exists()


def test_staff_cannot_use_customer_services(make_user):
    staff = make_user("s@example.test", "staff")
    with pytest.raises(cs.NotCustomerError):
        cs.add_address(staff, _data())


def test_save_checkout_address_never_raises(customer):
    snap = selectors.AddressSnapshot("Maria Rossi", "Via Roma 1", "50100", "Firenze", "FI", "", "")
    assert cs.save_checkout_address(customer, snap) is True
    assert cs.save_checkout_address(customer, snap) is True  # already saved: no duplicate
    assert Address.objects.filter(user=customer).count() == 1
    bad = selectors.AddressSnapshot("", "", "1", "", "x", "", "")
    assert cs.save_checkout_address(customer, bad) is False
    for n in range(2, 11):
        cs.add_address(customer, _data(n))
    other = selectors.AddressSnapshot(
        "Anna Bianchi", "Via Dante 9", "50100", "Firenze", "FI", "", ""
    )
    assert cs.save_checkout_address(customer, other) is False  # limit reached
    assert Address.objects.filter(user=customer).count() == 10


def test_selectors_scope_by_user(customer, make_user):
    other = make_user("other@example.test", "customer")
    mine = cs.add_address(customer, _data(1, phone="055 1", notes="ring"))
    theirs = cs.add_address(other, _data(2))
    assert [a.pk for a in selectors.addresses_of(customer.pk)] == [mine.pk]
    assert selectors.address_of(customer.pk, mine.pk) == mine
    assert selectors.address_of(customer.pk, theirs.pk) is None
    snap = selectors.address_snapshot(customer.pk, mine.pk)
    assert snap == selectors.AddressSnapshot(
        "Maria Rossi 1", "Via Roma 1", "50100", "Firenze", "FI", "055 1", "ring"
    )
    assert selectors.address_snapshot(customer.pk, theirs.pk) is None


def test_customer_overview(customer):
    cs.add_address(customer, _data())
    cs.add_address(customer, _data(2))
    ov = selectors.customer_overview(customer)
    assert (ov.level, ov.missing, ov.verified, ov.address_count) == (
        "guest",
        ("name", "phone"),
        False,
        2,
    )


def test_customer_overview_tells_when_verified_was_revoked(customer, django_assert_num_queries):
    from apps.audit.services import log_activity

    with django_assert_num_queries(3):  # profile_status (1), addresses, the revoked log
        assert selectors.customer_overview(customer).verified_revoked is False
    log_activity("customer.verified_revoked", obj=customer, data={"reason": "refused"})
    other = User.objects.create_user("other-rv@example.test", "pw-Str0ng!pass", role="customer")
    with django_assert_num_queries(3):
        assert selectors.customer_overview(customer).verified_revoked is True
    assert selectors.customer_overview(other).verified_revoked is False  # someone else's row
    # A customer who got Verified back is no longer "revoked".
    from apps.accounts.actors import SYSTEM
    from apps.accounts.services import grant_verified

    grant_verified(customer, "owner", actor=SYSTEM)
    assert selectors.customer_overview(customer).verified_revoked is False


def test_verified_login_email(customer, make_user):
    from allauth.account.models import EmailAddress

    assert selectors.verified_login_email(customer) is None  # no EmailAddress
    EmailAddress.objects.create(user=customer, email=customer.email, verified=False, primary=True)
    assert selectors.verified_login_email(customer) is None
    EmailAddress.objects.filter(user=customer).update(email=customer.email.upper(), verified=True)
    assert selectors.verified_login_email(customer) == customer.email.lower()
    EmailAddress.objects.filter(user=customer).update(email="else@example.test")
    assert selectors.verified_login_email(customer) is None
    EmailAddress.objects.filter(user=customer).update(email=customer.email)
    User.objects.filter(pk=customer.pk).update(is_active=False)
    customer.refresh_from_db()
    assert selectors.verified_login_email(customer) is None
    staff = make_user("s2@example.test", "staff")
    EmailAddress.objects.create(user=staff, email=staff.email, verified=True, primary=True)
    assert selectors.verified_login_email(staff) is None


def test_set_language(customer):
    assert cs.set_language(customer, "en") is True
    assert cs.set_language(customer, "en") is False
    assert User.objects.get(pk=customer.pk).language == "en"
    with pytest.raises(cs.InvalidInput):
        cs.set_language(customer, "xx")


def test_on_google_signup(customer):
    cs.on_google_signup(customer)
    assert CustomerProfile.objects.filter(user=customer).exists()
    rec = ConsentRecord.objects.get(user=customer)
    assert (rec.kind, rec.granted, rec.source) == ("privacy_ack", True, "google_signup")
    log = ActivityLog.objects.get(action="customer.signed_up")
    assert log.data == {"method": "google"}


def test_demo_customer_command(settings):
    settings.DEBUG = True
    call_command(
        "create_demo_customer", "--email", "Demo@Example.test", "--password", "pw-Str0ng!pass"
    )
    user = User.objects.get(email="demo@example.test")
    assert selectors.customer_level(user) == "registered"
    assert selectors.verified_login_email(user) == "demo@example.test"
    assert user.check_password("pw-Str0ng!pass")
    # Idempotent: a second run keeps one address.
    call_command(
        "create_demo_customer", "--email", "demo@example.test", "--password", "pw-Other!pass9"
    )
    assert Address.objects.filter(user=user).count() == 1
    assert User.objects.get(pk=user.pk).check_password("pw-Other!pass9")


def test_demo_customer_refuses_staff_email(make_user, settings):
    settings.DEBUG = True
    make_user("st@example.test", "staff")
    with pytest.raises(CommandError):
        call_command(
            "create_demo_customer", "--email", "st@example.test", "--password", "pw-Str0ng!pass"
        )


def test_demo_customer_refuses_without_debug(settings, monkeypatch):
    # Outside DEBUG it only runs in tests; hide the pytest marker to prove the guard.
    import sys

    settings.DEBUG = False
    monkeypatch.delitem(sys.modules, "pytest")
    with override_settings(DEBUG=False), pytest.raises(CommandError):
        call_command(
            "create_demo_customer", "--email", "d@example.test", "--password", "pw-Str0ng!pass"
        )
    monkeypatch.setitem(sys.modules, "pytest", pytest)
    assert not User.objects.filter(email="d@example.test").exists()
