"""Fix round 1 / A1: a stale in-memory user must not write onto an erased account."""

import pytest

from apps.accounts import customer_services as cs
from apps.accounts.models import Address, ConsentRecord, CustomerProfile, User
from apps.accounts.privacy_services import erase_customer
from apps.accounts.selectors import AddressSnapshot

pytestmark = pytest.mark.django_db


def _data() -> cs.AddressData:
    return cs.AddressData(
        recipient_name="Maria Rossi",
        street="Via Roma 1",
        cap="50100",
        city="Firenze",
        province="FI",
    )


@pytest.fixture
def stale(customer):
    """The user as an old request still holds it, plus a keeper for a pre-erase address."""
    address = cs.add_address(customer, _data())
    held = User.objects.get(pk=customer.pk)
    assert erase_customer(customer).done
    assert held.erased_at is None and held.is_active  # the stale copy still looks live
    return held, address


def _untouched(user_pk, address_count=0):
    row = User.objects.get(pk=user_pk)
    assert row.full_name == ""
    assert row.erased_at is not None and not row.is_active
    profile = CustomerProfile.objects.get(user_id=user_pk)
    assert profile.phone == ""
    assert not profile.newsletter_opt_in
    assert Address.objects.filter(user_id=user_pk).count() == address_count


def test_complete_profile_refused(stale):
    user, _ = stale
    with pytest.raises(cs.NotCustomerError):
        cs.complete_profile(
            user, full_name="Maria Rossi", phone="3331234567", first_address=_data()
        )
    _untouched(user.pk)


def test_add_address_refused(stale):
    user, _ = stale
    with pytest.raises(cs.NotCustomerError):
        cs.add_address(user, _data())
    _untouched(user.pk)


def test_update_delete_default_refused(stale):
    user, address = stale
    with pytest.raises(cs.NotCustomerError):
        cs.update_address(user, address.pk, _data())
    with pytest.raises(cs.NotCustomerError):
        cs.delete_address(user, address.pk)
    with pytest.raises(cs.NotCustomerError):
        cs.set_default_address(user, address.pk)
    _untouched(user.pk)


def test_save_checkout_address_writes_nothing(stale):
    user, _ = stale
    snap = AddressSnapshot(
        recipient="Maria Rossi",
        street="Via Roma 2",
        cap="50100",
        city="Firenze",
        province="FI",
        phone="",
        notes="",
    )
    assert cs.save_checkout_address(user, snap) is False
    _untouched(user.pk)


def test_set_language_refused(stale):
    user, _ = stale
    before = User.objects.get(pk=user.pk).language
    other = "en" if before != "en" else "it"
    with pytest.raises(cs.NotCustomerError):
        cs.set_language(user, other)
    assert User.objects.get(pk=user.pk).language == before


def test_set_newsletter_refused(stale):
    user, _ = stale
    consents = ConsentRecord.objects.filter(user_id=user.pk).count()
    with pytest.raises(cs.NotCustomerError):
        cs.set_newsletter(user, True)
    assert ConsentRecord.objects.filter(user_id=user.pk).count() == consents
    _untouched(user.pk)


def test_sign_out_everywhere_refused(stale):
    user, _ = stale
    epoch = User.objects.get(pk=user.pk).session_epoch
    with pytest.raises(cs.NotCustomerError):
        cs.sign_out_everywhere(user)
    assert User.objects.get(pk=user.pk).session_epoch == epoch


def test_on_google_signup_refused(stale):
    user, _ = stale
    consents = ConsentRecord.objects.filter(user_id=user.pk).count()
    with pytest.raises(cs.NotCustomerError):
        cs.on_google_signup(user)
    assert ConsentRecord.objects.filter(user_id=user.pk).count() == consents
