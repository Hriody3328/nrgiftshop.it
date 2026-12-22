"""plan-020 fix round 1: the DB guard on a purchase with live allocations (0009), the 0008 reverse
that refuses to drop money, neutral void reasons, `place_credit` never above the due."""

import uuid
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.stock.models import Purchase, PurchasePayment, Supplier, SupplierPayment
from apps.stock.services import credit as credit_mod
from apps.stock.services.purchase_edit import update_purchase
from apps.stock.services.purchases import void_purchase
from apps.stock.services.supplier_payments import (
    Allocation,
    pay_supplier,
    void_supplier_payment,
)

from .purchase_helpers import edit_kwargs, receive, today

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _pay(owner, supplier, amount, rows=()):
    return pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=today(),
        method="bank_transfer",
        amount=D(amount),
        allocations=list(rows),
    )[0]


@pytest.fixture
def allocated(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)
    header = _pay(owner, supplier, "10.00", [Allocation(p.pk, D("10.00"), D("10.00"))])
    return p, header


# ---- 1. DB guard (0009) -------------------------------------------------------------------------


def test_db_refuses_a_supplier_change_with_a_live_allocation(owner, allocated):
    p, _ = allocated
    other = Supplier.objects.create(name="Altro", created_by=owner)
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE stock_purchase SET supplier_id = %s WHERE id = %s", [other.pk, p.pk])
    assert Purchase.objects.get(pk=p.pk).supplier_id != other.pk


def test_db_refuses_a_void_with_a_live_allocation(owner, allocated):
    p, _ = allocated
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            "UPDATE stock_purchase SET voided_at = now(), voided_by_id = %s,"
            " void_reason = 'x' WHERE id = %s",
            [owner.pk, p.pk],
        )
    assert Purchase.objects.get(pk=p.pk).voided_at is None


def test_db_allows_other_updates_and_the_services_still_work(owner, supplier, variant, allocated):
    p, header = allocated
    with connection.cursor() as cur:
        cur.execute("UPDATE stock_purchase SET note = 'ok' WHERE id = %s", [p.pk])
    update_purchase(p.pk, actor=owner, **edit_kwargs(p, note="again"))
    void_purchase(
        p.pk, actor=owner, loaded_at=Purchase.objects.get(pk=p.pk).updated_at, reason="mistake"
    )
    assert Purchase.objects.get(pk=p.pk).voided_at is not None
    assert not PurchasePayment.objects.filter(purchase=p, voided_at__isnull=True).exists()
    # a purchase without a supplier may get one
    q = receive(owner, (variant, 1, "5.00"))
    update_purchase(q.pk, actor=owner, **edit_kwargs(q, supplier_id=supplier.pk))
    assert Purchase.objects.get(pk=q.pk).supplier_id == supplier.pk
    assert SupplierPayment.objects.get(pk=header.pk).voided_at is None


def test_db_allows_the_change_once_the_allocation_is_voided(owner, supplier, allocated):
    p, header = allocated
    void_supplier_payment(header.pk, actor=owner, reason="wrong")
    other = Supplier.objects.create(name="Altro", created_by=owner)
    with connection.cursor() as cur:
        cur.execute("UPDATE stock_purchase SET supplier_id = %s WHERE id = %s", [other.pk, p.pk])
    assert Purchase.objects.get(pk=p.pk).supplier_id == other.pk


def test_db_refuses_an_allocation_on_a_voided_purchase(owner, supplier, variant):
    """0010: the other direction of 0009. Credit must never be spent on a dead purchase."""
    p = receive(owner, (variant, 1, "5.00"), supplier_id=supplier.pk)
    void_purchase(
        p.pk, actor=owner, loaded_at=Purchase.objects.get(pk=p.pk).updated_at, reason="mistake"
    )
    header = _pay(owner, supplier, "10.00")  # all of it is credit
    with pytest.raises(IntegrityError, match="voided purchase"), transaction.atomic():
        PurchasePayment.objects.create(
            purchase=p,
            paid_on=header.paid_on,
            method=header.method,
            reference=header.reference,
            amount=D("5.00"),
            supplier_payment=header,
            entry_key=uuid.uuid4(),
            created_by=owner,
        )
    assert not PurchasePayment.objects.filter(supplier_payment=header).exists()


def _executor() -> MigrationExecutor:
    return MigrationExecutor(connection)


def _guards_in_place() -> bool:
    with connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_trigger WHERE tgname = 'stock_purchase_alloc_guard'")
        has_0009 = cur.fetchone()[0] == 1
        cur.execute(
            "SELECT position('voided purchase' IN prosrc) > 0 FROM pg_proc"
            " WHERE proname = 'stock_purchasepayment_allocation_guard'"
        )
        has_0010 = bool(cur.fetchone()[0])
    return has_0009 and has_0010


@pytest.mark.django_db(transaction=True)
def test_migration_0009_down_and_up(owner, supplier, variant):
    try:
        _executor().migrate([("stock", "0008_supplier_payment")])
        with connection.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM pg_trigger WHERE tgname = 'stock_purchase_alloc_guard'"
            )
            assert cur.fetchone()[0] == 0
        _executor().migrate([("stock", "0009_purchase_alloc_guard")])
        with connection.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM pg_trigger WHERE tgname = 'stock_purchase_alloc_guard'"
            )
            assert cur.fetchone()[0] == 1
    finally:
        call_command("migrate", verbosity=0)


# ---- 2. 0008 reverse -----------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_reversing_0008_refuses_while_supplier_payments_exist(owner, supplier, variant):
    _pay(owner, supplier, "10.00")
    try:
        with pytest.raises(RuntimeError, match="supplier payments"):
            _executor().migrate([("stock", "0007_purchase_confirm")])
        assert SupplierPayment.objects.count() == 1
        # refused before anything changed: the later guards (0009, 0010) are still there
        assert _guards_in_place()
    finally:
        call_command("migrate", verbosity=0)
    assert SupplierPayment.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_reversing_0008_works_when_there_are_no_supplier_payments(owner, supplier, variant):
    try:
        _executor().migrate([("stock", "0007_purchase_confirm")])
    finally:
        call_command("migrate", verbosity=0)


# ---- 3. neutral void reasons --------------------------------------------------------------


def test_void_supplier_payment_keeps_the_owner_text_on_the_header_only(owner, allocated):
    _p, header = allocated
    void_supplier_payment(header.pk, actor=owner, reason="refund EUR 500")
    assert SupplierPayment.objects.get(pk=header.pk).void_reason == "refund EUR 500"
    row = PurchasePayment.objects.get(supplier_payment=header)
    assert row.void_reason == "Supplier payment voided"
    assert row.voided_at is not None


# ---- 4. place_credit never above the due ---------------------------------------------------------


def test_place_credit_on_a_purchase_with_a_payment_places_at_most_the_due(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)  # 10.00
    pay_supplier(  # lands on the purchase through the normal path
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=today(),
        method="cash",
        amount=D("4.00"),
        allocations=[Allocation(p.pk, D("4.00"), D("10.00"))],
    )
    _pay(owner, supplier, "50.00")  # 50.00 of credit
    with transaction.atomic():
        credit_mod.lock_supplier(supplier.pk)
        placed = credit_mod.place_credit(Purchase.objects.get(pk=p.pk), who=owner)
    assert placed == D("6.00")
    live = PurchasePayment.objects.filter(purchase=p, voided_at__isnull=True)
    assert sum(r.amount for r in live) == D("10.00")
