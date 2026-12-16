"""place_order with a saved account address, R11, R15 (plan-007 F08, S06; T30, T34c)."""

import uuid
from decimal import Decimal

import pytest
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Address as SavedAddress
from apps.accounts.models import User
from apps.accounts.selectors import AddressSnapshot
from apps.orders import emails
from apps.orders.errors import LimitReached, ValidationFailed
from apps.orders.models import Order
from apps.orders.services import placement
from apps.orders.services.placement import (
    Address,
    Contact,
    PlaceOrderInput,
    lock_placement_keys,
    place_order,
)
from apps.orders.tests.factories import make_order
from apps.orders.tests.svc import fingerprint_for, items_of, make_customer, stock_up
from apps.shop.models import CapKind, CapZone

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 10)
    return variant


def place_saved(variant, user, address_id, *, delivery="standard", email=None, address=None):
    items = items_of((variant, 1))
    cap = "50100"
    fp = fingerprint_for(items, option="A", delivery=delivery, cap=cap, user=user)
    return place_order(
        PlaceOrderInput(
            items=items,
            contact=Contact(
                email=email or (user.email if user else "g@example.test"), name="Maria"
            ),
            address=address or Address(),
            delivery_method=delivery,
            payment_option="A",
            language="it",
            checkout_key=uuid.uuid4().hex,
            quote_fingerprint=fp,
            terms_version="1",
            privacy_version="1",
            placed_ip_key="ip-1",
            placed_session_hash="sess-1",
            user=user,
            saved_address_id=address_id,
        )
    )


def test_snapshot_fills_the_order_address(stocked):
    user = make_customer()
    saved = SavedAddress.objects.create(
        user=user,
        recipient_name="Anna Verdi",
        street="Via Dante 5",
        cap="50100",
        city="Firenze",
        province="FI",
        phone="3331112222",
        notes="Citofono 3",
    )
    o = place_saved(stocked, user, saved.pk).order
    assert (o.addr_recipient, o.addr_street, o.addr_cap, o.addr_city) == (
        "Anna Verdi",
        "Via Dante 5",
        "50100",
        "Firenze",
    )
    assert (o.addr_province, o.addr_phone, o.addr_notes) == ("FI", "3331112222", "Citofono 3")
    # later edits of the saved address never touch the order
    SavedAddress.objects.filter(pk=saved.pk).update(street="Elsewhere 9")
    o.refresh_from_db()
    assert o.addr_street == "Via Dante 5"


def test_posted_address_is_ignored_when_a_saved_one_is_chosen(stocked):
    user = make_customer()
    saved = SavedAddress.objects.filter(user=user).get()
    posted = Address(recipient="X", street="Posted 1", cap="00100", city="Roma", province="RM")
    o = place_saved(stocked, user, saved.pk, address=posted).order
    assert o.addr_street == "Via Roma 1" and o.addr_cap == "50100"


def test_foreign_and_missing_ids_give_the_same_error(stocked):
    user, other = make_customer(), make_customer()
    foreign = SavedAddress.objects.get(user=other).pk
    errors = []
    for bad in (foreign, 999999):
        with pytest.raises(ValidationFailed) as exc:
            place_saved(stocked, user, bad)
        errors.append(exc.value.errors)
    assert errors[0] == errors[1] and list(errors[0]) == ["saved_address"]
    assert not Order.objects.exists()


def test_anonymous_with_an_id_is_refused(stocked):
    other = make_customer()
    with pytest.raises(ValidationFailed) as exc:
        place_saved(stocked, None, SavedAddress.objects.get(user=other).pk)
    assert list(exc.value.errors) == ["saved_address"]


def test_pickup_ignores_the_saved_id(stocked):
    user = make_customer()
    o = place_saved(stocked, user, 999999, delivery="pickup").order
    assert o.addr_street == "" and o.delivery_method == "pickup"


def test_a_saved_address_skips_the_manual_checks_but_the_snapshot_is_checked(stocked, monkeypatch):
    user = make_customer()
    saved = SavedAddress.objects.get(user=user)
    # a blank manual address is fine with a saved id ...
    place_saved(stocked, user, saved.pk)
    # ... and a snapshot the manual checks would refuse is refused inside the transaction
    bad = AddressSnapshot("A", "Via 1", "5010", "Firenze", "FI", "", "")
    monkeypatch.setattr(placement, "address_snapshot", lambda uid, aid: bad)
    with pytest.raises(ValidationFailed) as exc:
        place_saved(stocked, user, saved.pk)
    assert list(exc.value.errors) == ["address"]


def test_the_quote_uses_the_saved_address_cap(stocked):
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
    user = make_customer()
    saved = SavedAddress.objects.get(user=user)
    o = place_saved(stocked, user, saved.pk, delivery="express").order
    assert o.delivery_method == "express" and o.shipping_fee == Decimal("9.90")


def test_erased_or_inactive_account_cannot_place(stocked):
    for fields in (
        {"is_active": False},
        {"is_active": False, "erased_at": timezone.now()},
    ):
        user = make_customer()
        saved = SavedAddress.objects.get(user=user)
        stale = User.objects.get(pk=user.pk)
        User.objects.filter(pk=user.pk).update(**fields)
        with pytest.raises(LimitReached):
            place_saved(stocked, stale, saved.pk)
    assert not Order.objects.exists()


def test_erased_invalid_email_is_rejected(stocked):
    with pytest.raises(ValidationFailed) as exc:
        place_saved(
            stocked,
            None,
            None,
            email="erased-5@erased.invalid",
            address=Address(
                recipient="A", street="Via 1", cap="50100", city="Firenze", province="FI"
            ),
        )
    assert list(exc.value.errors) == ["email"]


def test_email_of_skips_the_erased_domain():
    assert emails._email_of(make_order(email="erased-1@erased.invalid")) == ""
    assert emails._email_of(make_order(email="A@Example.test")) == "a@example.test"


def test_lock_placement_keys_can_be_taken_inside_a_transaction():
    user = make_customer()
    with transaction.atomic():
        lock_placement_keys(user_id=user.pk, emails=[user.email.upper(), ""])
        lock_placement_keys(emails=["x@example.test"])
