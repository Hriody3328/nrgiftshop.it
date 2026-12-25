"""plan-005 V11/V25/V30 in the DB: the reserved = Σ active reservations invariant, reservation
and OrderLineLot triggers, the sale_out movement shape. Orders are made through the app registry
helpers (stock never imports apps.orders)."""

import uuid

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import F

from apps.stock.models import (
    MovementKind,
    OrderLineLot,
    StockMovement,
    StockReservation,
    VariantStock,
)
from apps.stock.services.movements import record
from apps.stock.tests.reservation_helpers import _order_line, hold_stock
from apps.stock.tests.test_customer_return_guards import give_back, return_line_for, sold

pytestmark = pytest.mark.django_db


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def refused(statement: str, params: list | None = None) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        sql(statement, params)


def assert_commit_would_fail(action) -> None:
    try:
        with pytest.raises(IntegrityError), transaction.atomic():
            action()
            sql("SET CONSTRAINTS ALL IMMEDIATE")
    finally:
        sql("SET CONSTRAINTS ALL DEFERRED")


def test_reserved_counter_without_reservation_fails_at_commit(variant, make_lot):
    make_lot(variant, 5)
    assert_commit_would_fail(
        lambda: VariantStock.objects.filter(pk=variant.pk).update(reserved=F("reserved") + 1)
    )


def test_reservation_without_counter_fails_at_commit(variant, make_lot):
    make_lot(variant, 5)
    line = _order_line(variant, 2)
    assert_commit_would_fail(
        lambda: StockReservation.objects.create(order_line=line, variant=variant, qty=2)
    )


def test_matching_reservation_and_counter_pass(variant, make_lot):
    make_lot(variant, 5)
    hold_stock(variant, 3, parts=2)
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql("SET CONSTRAINTS ALL DEFERRED")
    assert VariantStock.objects.get(pk=variant.pk).reserved == 3


def test_releasing_without_lowering_the_counter_fails(variant, make_lot):
    make_lot(variant, 5)
    rows = hold_stock(variant, 2)
    assert_commit_would_fail(
        lambda: StockReservation.objects.filter(pk=rows[0].pk).update(status="released")
    )


def test_release_with_counter_passes(variant, make_lot):
    make_lot(variant, 5)
    rows = hold_stock(variant, 2)
    StockReservation.objects.filter(pk=rows[0].pk).update(status="released")
    VariantStock.objects.filter(pk=variant.pk).update(reserved=0)
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql("SET CONSTRAINTS ALL DEFERRED")


def test_reserved_cannot_exceed_on_hand(variant, make_lot):
    make_lot(variant, 2)
    with pytest.raises(IntegrityError), transaction.atomic():
        VariantStock.objects.filter(pk=variant.pk).update(reserved=3)


def test_reservation_columns_are_fixed_and_status_moves_once(variant, make_lot, variant2):
    make_lot(variant, 5)
    row = hold_stock(variant, 2)[0]
    other = _order_line(variant, 1)
    refused("UPDATE stock_stockreservation SET qty = 1 WHERE id = %s", [row.pk])
    refused(
        "UPDATE stock_stockreservation SET variant_id = %s WHERE id = %s", [variant2.pk, row.pk]
    )
    refused(
        "UPDATE stock_stockreservation SET order_line_id = %s WHERE id = %s", [other.pk, row.pk]
    )
    refused("DELETE FROM stock_stockreservation WHERE id = %s", [row.pk])
    sql("UPDATE stock_stockreservation SET status = 'consumed' WHERE id = %s", [row.pk])
    for target in ("active", "released", "consumed"):
        # a finished reservation never changes again (even to itself via another value)
        if target != "consumed":
            refused("UPDATE stock_stockreservation SET status = %s WHERE id = %s", [target, row.pk])
    VariantStock.objects.filter(pk=variant.pk).update(reserved=0)  # keep the invariant for teardown


def test_status_cannot_jump_from_released_to_active(variant, make_lot):
    make_lot(variant, 5)
    row = hold_stock(variant, 1)[0]
    sql("UPDATE stock_stockreservation SET status = 'released' WHERE id = %s", [row.pk])
    refused("UPDATE stock_stockreservation SET status = 'active' WHERE id = %s", [row.pk])
    VariantStock.objects.filter(pk=variant.pk).update(reserved=0)


def test_one_reservation_per_order_line(variant, make_lot):
    make_lot(variant, 5)
    row = hold_stock(variant, 1)[0]
    with pytest.raises(IntegrityError), transaction.atomic():
        StockReservation.objects.create(order_line=row.order_line, variant=variant, qty=1)


@pytest.mark.parametrize("kw", [{"qty": 0}, {"status": "lost"}])
def test_reservation_checks(variant, make_lot, kw):
    line = _order_line(variant, 1)
    with pytest.raises(IntegrityError), transaction.atomic():
        StockReservation.objects.create(**{"order_line": line, "variant": variant, "qty": 1, **kw})


# ---- OrderLineLot -------------------------------------------------------------------------------
@pytest.fixture
def took(variant, make_lot):
    return sold(variant, make_lot)  # a lot of 5, 2 of them sold to one line


def test_orderlinelot_checks(took):
    for kw in ({"qty": 0}, {"returned_qty": 3}):
        with pytest.raises(IntegrityError), transaction.atomic():
            OrderLineLot.objects.create(
                order_line=_order_line(took.lot.variant, 2),
                lot=took.lot,
                **{"qty": 2, "unit_cost": "1.00", **kw},
            )
    with pytest.raises(IntegrityError), transaction.atomic():  # one row per (line, lot)
        OrderLineLot.objects.create(
            order_line=took.order_line, lot=took.lot, qty=1, unit_cost="1.00"
        )


def test_orderlinelot_is_immutable_except_returned_up(took):
    refused("DELETE FROM stock_orderlinelot WHERE id = %s", [took.pk])
    refused("UPDATE stock_orderlinelot SET qty = 1 WHERE id = %s", [took.pk])
    refused("UPDATE stock_orderlinelot SET unit_cost = 1 WHERE id = %s", [took.pk])
    # going up needs the matching movement (plan-012, checked at COMMIT)
    give_back(took, return_line_for(took.order_line))
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql("SET CONSTRAINTS ALL DEFERRED")
    refused("UPDATE stock_orderlinelot SET returned_qty = 0 WHERE id = %s", [took.pk])
    refused("UPDATE stock_orderlinelot SET returned_qty = 3 WHERE id = %s", [took.pk])  # > qty


# ---- sale_out movement shape --------------------------------------------------------------------
def _sale(variant, lot, line, **kw):
    values = {
        "kind": MovementKind.SALE_OUT,
        "variant_id": variant.pk,
        "on_hand_delta": -1,
        "damaged_delta": 0,
        "batch": uuid.uuid4(),
        "user": None,
        "lot_id": lot.pk,
        "order_line_id": line.pk,
    }
    values.update(kw)
    return record(**values)


def test_sale_out_movement_shape(variant, make_lot):
    lot = make_lot(variant, 5)
    line = _order_line(variant, 1)
    move = _sale(variant, lot, line)
    assert StockMovement.objects.get(pk=move.pk).order_line_id == line.pk
    for bad in (
        {"on_hand_delta": 1},
        {"on_hand_delta": 0},
        {"damaged_delta": 1},
        {"lot_id": None},
        {"order_line_id": None},
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            _sale(variant, lot, line, **bad)
    sql("SET CONSTRAINTS ALL DEFERRED")


def test_other_kinds_must_not_need_an_order_line(variant, make_lot):
    lot = make_lot(variant, 5)
    # an adjust_out is still valid without an order line
    record(
        kind=MovementKind.ADJUST_OUT,
        variant_id=variant.pk,
        on_hand_delta=-1,
        damaged_delta=0,
        batch=uuid.uuid4(),
        user=None,
        lot_id=lot.pk,
    )
    sql("SET CONSTRAINTS ALL DEFERRED")
