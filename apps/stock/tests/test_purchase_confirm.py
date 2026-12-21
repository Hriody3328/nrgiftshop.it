"""plan-019: confirming a purchase locks it against edits; only the owner may still void it."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.stock.errors import (
    LockedError,
    PermissionDeniedError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import Purchase, VariantStock
from apps.stock.services.purchase_edit import update_purchase
from apps.stock.services.purchase_payments import add_payment, void_payment
from apps.stock.services.purchases import confirm_purchase, void_purchase

from .purchase_helpers import edit_kwargs, receive, set_created_at, today

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _fresh(p: Purchase) -> Purchase:
    return Purchase.objects.get(pk=p.pk)


def _confirm(p: Purchase, actor) -> Purchase:
    return confirm_purchase(p.pk, actor=actor, loaded_at=_fresh(p).updated_at)


def _on_hand(variant) -> int:
    return VariantStock.objects.get(variant=variant).on_hand


def test_owner_confirms_stock_and_payments_unchanged(owner, variant):
    p = receive(owner, (variant, 3, "5.00"))
    before = _on_hand(variant)
    out = _confirm(p, owner)
    assert out.confirmed_at is not None
    assert out.confirmed_by_id == owner.pk
    assert _on_hand(variant) == before
    assert ActivityLog.objects.filter(
        action="stock.purchase_confirmed", object_id=str(p.pk)
    ).exists()


def test_staff_author_confirms_own_purchase(staff, variant):
    p = receive(staff, (variant, 1, "5.00"))
    assert _confirm(p, staff).confirmed_by_id == staff.pk


def test_staff_cannot_confirm_someone_elses_purchase(owner, staff, variant):
    p = receive(owner, (variant, 1, "5.00"))
    with pytest.raises(PermissionDeniedError):
        _confirm(p, staff)
    assert _fresh(p).confirmed_at is None


def test_staff_cannot_confirm_after_the_window(staff, variant):
    p = receive(staff, (variant, 1, "5.00"))
    set_created_at(p, timezone.now() - timedelta(hours=25))
    with pytest.raises(LockedError):
        _confirm(p, staff)


def test_confirm_twice_is_refused(owner, variant):
    p = receive(owner, (variant, 1, "5.00"))
    _confirm(p, owner)
    with pytest.raises(LockedError):
        _confirm(p, owner)


def test_confirm_with_a_stale_page_is_refused(owner, variant):
    p = receive(owner, (variant, 1, "5.00"))
    loaded = _fresh(p).updated_at
    update_purchase(p.pk, actor=owner, **edit_kwargs(p, invoice_ref="X-1"))
    with pytest.raises(StaleEditError):
        confirm_purchase(p.pk, actor=owner, loaded_at=loaded)
    assert _fresh(p).confirmed_at is None


def test_confirm_voided_purchase_refused(owner, variant):
    p = receive(owner, (variant, 1, "5.00"))
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="mistake")
    with pytest.raises(LockedError):
        _confirm(p, owner)


def test_confirm_needs_bill_total_when_rates_exclude_vat(owner, variant, shop_settings):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    p = receive(owner, (variant, 2, "5.00"), bill_total=D("12.20"))
    # an older purchase (made before the bill total was required) can still lack it
    Purchase.objects.filter(pk=p.pk).update(bill_total=None)
    with pytest.raises(ValidationFailed):
        _confirm(p, owner)
    update_purchase(p.pk, actor=owner, **edit_kwargs(p), bill_total=D("12.20"))
    assert _confirm(p, owner).confirmed_at is not None


def test_system_cannot_confirm(variant, owner):
    from apps.accounts.actors import SYSTEM

    p = receive(owner, (variant, 1, "5.00"))
    with pytest.raises(PermissionDeniedError):
        confirm_purchase(p.pk, actor=SYSTEM, loaded_at=_fresh(p).updated_at)


def test_confirmed_purchase_cannot_be_edited_even_by_the_owner(owner, variant):
    p = receive(owner, (variant, 1, "5.00"))
    _confirm(p, owner)
    with pytest.raises(LockedError):
        update_purchase(p.pk, actor=owner, **edit_kwargs(p, invoice_ref="changed"))
    assert _fresh(p).invoice_ref == ""


def test_confirmed_purchase_staff_author_cannot_void(staff, variant):
    p = receive(staff, (variant, 1, "5.00"))
    _confirm(p, staff)
    with pytest.raises(PermissionDeniedError):
        void_purchase(p.pk, actor=staff, loaded_at=_fresh(p).updated_at, reason="mistake")
    assert _fresh(p).voided_at is None


def test_confirmed_purchase_owner_can_void(owner, staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    before = _on_hand(variant)
    _confirm(p, staff)
    void_purchase(p.pk, actor=owner, loaded_at=_fresh(p).updated_at, reason="wrong supplier")
    assert _fresh(p).voided_at is not None
    assert _on_hand(variant) == before - 2


def test_unconfirmed_staff_purchase_staff_can_still_void(staff, variant):
    p = receive(staff, (variant, 1, "5.00"))
    void_purchase(p.pk, actor=staff, loaded_at=p.updated_at, reason="mistake")
    assert _fresh(p).voided_at is not None


def test_payments_still_work_after_confirm(staff, variant):
    p = receive(staff, (variant, 2, "5.00"))
    _confirm(p, staff)
    pay, _ = add_payment(
        p.pk, actor=staff, amount=D("4.00"), entry_key=uuid.uuid4(), paid_on=today(), method="cash"
    )
    assert _fresh(p).pay_state == "partial"
    void_payment(p.pk, pay.pk, actor=staff, reason="typo")
    assert _fresh(p).pay_state == "unpaid"


def test_db_refuses_half_confirmed_row(owner, variant):
    p = receive(owner, (variant, 1, "5.00"))
    with pytest.raises(IntegrityError), transaction.atomic():
        Purchase.objects.filter(pk=p.pk).update(confirmed_at=timezone.now())


def test_existing_purchases_stay_unconfirmed(owner, variant):
    p = receive(owner, (variant, 1, "5.00"))
    assert _fresh(p).confirmed_at is None
    update_purchase(p.pk, actor=owner, **edit_kwargs(p, invoice_ref="ok"))
    assert _fresh(p).invoice_ref == "ok"
