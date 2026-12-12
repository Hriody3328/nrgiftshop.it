"""T1: every CHECK and UNIQUE. Each bad row is tried inside its own savepoint."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.stock.models import (
    DamagedLot,
    Purchase,
    PurchaseLine,
    StockLot,
    StockMovement,
    Supplier,
    SupplierCredit,
    VariantStock,
)

pytestmark = pytest.mark.django_db


def bad(fn):
    with pytest.raises(IntegrityError), transaction.atomic():
        fn()


def _purchase(owner, **kw) -> Purchase:
    kw.setdefault("date", date(2026, 1, 5))
    kw.setdefault("rates_include_vat", True)
    return Purchase.objects.create(entry_key=uuid.uuid4(), created_by=owner, **kw)


def test_supplier_name_filled_and_unique_case_insensitive(owner):
    bad(lambda: Supplier.objects.create(name="   "))
    Supplier.objects.create(name="Fiorita")
    bad(lambda: Supplier.objects.create(name="FIORITA"))


def test_purchase_void_fields_go_together(owner):
    now = timezone.now()
    bad(lambda: _purchase(owner, voided_at=now, void_reason="typo"))
    bad(lambda: _purchase(owner, voided_by=owner))
    bad(lambda: _purchase(owner, voided_at=now, voided_by=owner, void_reason="  "))
    ok = _purchase(owner, voided_at=now, voided_by=owner, void_reason="typo")
    assert ok.pk


def test_purchase_entry_key_is_unique(owner):
    first = _purchase(owner)
    bad(
        lambda: Purchase.objects.create(
            entry_key=first.entry_key, date=first.date, rates_include_vat=True
        )
    )


@pytest.mark.parametrize(
    ("qty", "cost"),
    [(0, "1.00"), (100_000, "1.00"), (1, "-0.01"), (1, "100000.00")],
)
def test_purchase_line_bounds(owner, variant, qty, cost):
    purchase = _purchase(owner)
    bad(
        lambda: PurchaseLine.objects.create(
            purchase=purchase, variant=variant, qty=qty, unit_cost=Decimal(cost)
        )
    )


def test_purchase_line_one_live_line_per_variant(owner, variant):
    purchase = _purchase(owner)
    line = PurchaseLine.objects.create(
        purchase=purchase, variant=variant, qty=1, unit_cost=Decimal("0.00")
    )
    bad(
        lambda: PurchaseLine.objects.create(
            purchase=purchase, variant=variant, qty=2, unit_cost=Decimal("1.00")
        )
    )
    PurchaseLine.objects.filter(pk=line.pk).update(voided_at=timezone.now())
    PurchaseLine.objects.create(purchase=purchase, variant=variant, qty=2, unit_cost=Decimal("1"))


def _lot(variant, **kw) -> StockLot:
    base = {
        "variant": variant,
        "source": "adjustment",
        "received_on": date(2026, 1, 5),
        "qty_in": 5,
        "qty_left": 0,
        "unit_cost": Decimal("1.00"),
        "cost_includes_vat": True,
    }
    return StockLot.objects.create(**{**base, **kw})


def test_lot_constraints(owner, variant):
    bad(lambda: _lot(variant, qty_in=0))
    bad(lambda: _lot(variant, qty_left=-1))
    bad(lambda: _lot(variant, qty_left=6))
    bad(lambda: _lot(variant, unit_cost=Decimal("-1")))
    bad(lambda: _lot(variant, unit_cost=Decimal("100000.00")))
    bad(lambda: _lot(variant, voided_at=timezone.now(), qty_left=1))  # voided must be empty
    assert _lot(variant, voided_at=timezone.now()).pk  # empty + voided is fine


def test_lot_source_matches_purchase_line(owner, variant):
    line = PurchaseLine.objects.create(
        purchase=_purchase(owner), variant=variant, qty=1, unit_cost=Decimal("1")
    )
    bad(lambda: _lot(variant, source="purchase"))  # purchase lot needs a line
    bad(lambda: _lot(variant, source="adjustment", purchase_line=line))
    assert _lot(variant, source="purchase", purchase_line=line).pk
    bad(lambda: _lot(variant, source="purchase", purchase_line=line))  # one lot per line


def test_variant_stock_counters(variant):
    row = VariantStock.objects.get(pk=variant.pk)
    assert (row.on_hand, row.reserved, row.damaged) == (0, 0, 0)
    for field, value in (("on_hand", -1), ("reserved", -1), ("damaged", -1), ("reserved", 1)):
        bad(lambda f=field, v=value: VariantStock.objects.filter(pk=variant.pk).update(**{f: v}))


def test_damaged_lot_constraints(owner, variant, make_lot):
    lot = make_lot(variant, 5)
    base = {
        "variant": variant,
        "lot": lot,
        "source": "stock",
        "qty_in": 1,
        "qty_left": 0,
        "unit_cost": Decimal("1.00"),
        "cost_includes_vat": True,
    }
    bad(lambda: DamagedLot.objects.create(**{**base, "qty_in": 0}))
    bad(lambda: DamagedLot.objects.create(**{**base, "qty_left": 2}))
    bad(lambda: DamagedLot.objects.create(**{**base, "qty_left": -1}))
    bad(lambda: DamagedLot.objects.create(**{**base, "unit_cost": Decimal("100000")}))


def test_supplier_credit_range(supplier):
    bad(lambda: SupplierCredit.objects.create(supplier=supplier, amount=Decimal("-1")))
    # 10^8 and above cannot even be stored (numeric(10, 2)); the CHECK backs that up
    assert SupplierCredit.objects.create(supplier=supplier, amount=Decimal("99999999.99")).pk
    assert SupplierCredit.objects.create(supplier=supplier, amount=Decimal("0.00")).pk


def _move(variant, kind, oh, dm, **fk) -> StockMovement:
    return StockMovement.objects.create(
        variant=variant, kind=kind, on_hand_delta=oh, damaged_delta=dm, batch=uuid.uuid4(), **fk
    )


def test_every_movement_kind_has_its_shape(owner, variant, supplier, make_lot, make_damaged):
    lot = make_lot(variant, 6)
    line = lot.purchase_line
    dlot = make_damaged(lot, 2)
    credit = SupplierCredit.objects.create(supplier=supplier, amount=Decimal("1"))
    good = [
        ("purchase_in", 3, 0, {"lot": lot, "purchase_line": line}),
        ("purchase_fix", -2, 0, {"lot": lot, "purchase_line": line}),
        ("adjust_in", 1, 0, {"lot": lot}),
        ("adjust_out", -1, 0, {"lot": lot}),
        ("damaged_in", -2, 2, {"lot": lot, "damaged_lot": dlot}),
        ("write_off", 0, -1, {"damaged_lot": dlot}),
        ("repair_in", 1, -1, {"lot": lot, "damaged_lot": dlot}),
        ("supplier_return", -1, 0, {"lot": lot, "supplier_credit": credit}),
        ("supplier_return", 0, -1, {"damaged_lot": dlot, "supplier_credit": credit}),
    ]
    for kind, oh, dm, fk in good:
        assert _move(variant, kind, oh, dm, **fk).pk, kind
    broken = [
        ("purchase_in", 0, 0, {"lot": lot, "purchase_line": line}),
        ("purchase_in", 3, 0, {"lot": lot}),  # no purchase line
        ("purchase_fix", 0, 0, {"lot": lot, "purchase_line": line}),
        ("adjust_in", -1, 0, {"lot": lot}),
        ("adjust_in", 1, 1, {"lot": lot}),
        ("adjust_out", 1, 0, {"lot": lot}),
        ("damaged_in", -2, 1, {"lot": lot, "damaged_lot": dlot}),  # dm must be -oh
        ("damaged_in", -2, 2, {"lot": lot}),
        ("write_off", 1, -1, {"damaged_lot": dlot}),
        ("write_off", 0, 1, {"damaged_lot": dlot}),
        ("repair_in", 2, -1, {"lot": lot, "damaged_lot": dlot}),  # oh must be -dm
        ("supplier_return", -1, 0, {"lot": lot}),  # no credit
        ("supplier_return", -1, -1, {"lot": lot, "supplier_credit": credit}),
        ("nonsense", 1, 0, {"lot": lot}),
    ]
    for kind, oh, dm, fk in broken:
        bad(lambda k=kind, o=oh, d=dm, f=fk: _move(variant, k, o, d, **f))
