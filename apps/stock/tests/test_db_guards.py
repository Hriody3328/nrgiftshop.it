"""T2: append-only, no-delete, immutable columns and the deferred invariant trigger."""

import uuid
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models import F
from django.utils import timezone

from apps.stock.models import StockLot, StockMovement, VariantStock

pytestmark = pytest.mark.django_db


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def refused(statement: str, params: list | None = None) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(statement, params)


def check_now() -> None:
    sql("SET CONSTRAINTS ALL IMMEDIATE")


def assert_commit_would_fail(action) -> None:
    """Run `action` in a savepoint, fire the deferred triggers, expect the violation."""
    try:
        with pytest.raises(IntegrityError), transaction.atomic():
            action()
            check_now()
    finally:
        sql("SET CONSTRAINTS ALL DEFERRED")


def test_movement_is_append_only(variant, make_lot):
    lot = make_lot(variant, 3)
    move = StockMovement.objects.get(lot=lot)
    refused("UPDATE stock_stockmovement SET note = 'x' WHERE id = %s", [move.pk])
    refused("DELETE FROM stock_stockmovement WHERE id = %s", [move.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        StockMovement.objects.filter(pk=move.pk).update(reason="x")


def test_history_rows_are_never_deleted(variant, supplier, make_lot, make_damaged):
    lot = make_lot(variant, 3, supplier=supplier)
    dlot = make_damaged(lot, 1)
    line = lot.purchase_line
    refused("DELETE FROM stock_stocklot WHERE id = %s", [lot.pk])
    refused("DELETE FROM stock_damagedlot WHERE id = %s", [dlot.pk])
    refused("DELETE FROM stock_purchaseline WHERE id = %s", [line.pk])
    refused("DELETE FROM stock_purchase WHERE id = %s", [line.purchase_id])
    from apps.stock.models import SupplierCredit

    credit = SupplierCredit.objects.create(supplier=supplier, amount=Decimal("1"))
    refused("DELETE FROM stock_suppliercredit WHERE id = %s", [credit.pk])


def test_fixed_columns_of_lots_cannot_change(variant, variant2, make_lot, make_damaged):
    lot = make_lot(variant, 3)
    dlot = make_damaged(lot, 1)
    for column, value in (
        ("variant_id", variant2.pk),
        ("source", "adjustment"),
        ("purchase_line_id", None),
        ("created_at", timezone.now()),
    ):
        refused(f"UPDATE stock_stocklot SET {column} = %s WHERE id = %s", [value, lot.pk])  # noqa: S608
    for column, value in (
        ("variant_id", variant2.pk),
        ("lot_id", lot.pk + 1000),
        ("source", "return"),
        ("unit_cost", Decimal("99")),
        ("cost_includes_vat", False),
    ):
        refused(f"UPDATE stock_damagedlot SET {column} = %s WHERE id = %s", [value, dlot.pk])  # noqa: S608
    # a unit-cost fix on a lot is allowed (future FIFO cost only)
    StockLot.objects.filter(pk=lot.pk).update(unit_cost=Decimal("11.00"))


def test_service_style_writes_pass_the_invariant(variant, make_lot, make_damaged):
    lot = make_lot(variant, 5)
    make_damaged(lot, 2)
    check_now()
    sql("SET CONSTRAINTS ALL DEFERRED")
    row = VariantStock.objects.get(pk=variant.pk)
    assert (row.on_hand, row.damaged) == (3, 2)


def test_lot_without_counter_fails_at_commit(variant):
    def action():
        StockLot.objects.create(
            variant=variant,
            source="adjustment",
            received_on=timezone.localdate(),
            qty_in=4,
            qty_left=4,
            unit_cost=Decimal("1"),
            cost_includes_vat=True,
        )

    assert_commit_would_fail(action)


def test_counter_without_lot_fails_at_commit(variant):
    assert_commit_would_fail(
        lambda: VariantStock.objects.filter(pk=variant.pk).update(on_hand=F("on_hand") + 1)
    )


def test_damaged_counter_without_damaged_lot_fails(variant):
    assert_commit_would_fail(
        lambda: VariantStock.objects.filter(pk=variant.pk).update(damaged=F("damaged") + 1)
    )


def test_lot_change_without_counter_fails(variant, make_lot):
    lot = make_lot(variant, 5)
    assert_commit_would_fail(
        lambda: StockLot.objects.filter(pk=lot.pk).update(qty_left=F("qty_left") - 1)
    )


def test_deleting_the_counter_row_of_a_stocked_variant_fails(variant, make_lot):
    make_lot(variant, 2)
    # on_hand = 2 would be lost: the check re-reads, a missing row counts as 0
    assert_commit_would_fail(
        lambda: sql("DELETE FROM stock_variantstock WHERE variant_id = %s", [variant.pk])
    )


def test_zero_counter_row_deletes_freely(variant):
    sql("DELETE FROM stock_variantstock WHERE variant_id = %s", [variant.pk])
    check_now()
    sql("SET CONSTRAINTS ALL DEFERRED")


def test_cancelling_updates_are_checked_by_sums_not_by_deltas(variant, variant2, make_lot):
    """Moving a unit between two variants' counters cancels out in total but not per variant."""
    make_lot(variant, 3)
    make_lot(variant2, 3)

    def action():
        VariantStock.objects.filter(pk=variant.pk).update(on_hand=F("on_hand") + 1)
        VariantStock.objects.filter(pk=variant2.pk).update(on_hand=F("on_hand") - 1)

    assert_commit_would_fail(action)


def test_movement_rows_do_not_need_counters(variant, make_lot):
    lot = make_lot(variant, 2)
    StockMovement.objects.create(
        variant=variant,
        kind="adjust_in",
        on_hand_delta=1,
        damaged_delta=0,
        lot=lot,
        batch=uuid.uuid4(),
    )
    check_now()
    sql("SET CONSTRAINTS ALL DEFERRED")
