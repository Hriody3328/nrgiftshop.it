"""plan-012 A1: the DB guards of customer return movements (stock 0013) and the stock check. Rows
of `orders` are made through the app registry (stock never imports apps.orders)."""

import uuid

import pytest
from django.apps import apps
from django.db import IntegrityError, connection, transaction
from django.db.models import F

from apps.stock import checks
from apps.stock.models import (
    DamagedLot,
    DamagedSource,
    MovementKind,
    OrderLineLot,
    StockLot,
    StockMovement,
    VariantStock,
)
from apps.stock.services.movements import record
from apps.stock.tests.reservation_helpers import _order_line

pytestmark = pytest.mark.django_db


def sql(statement: str) -> None:
    with connection.cursor() as cur:
        cur.execute(statement)


def commit_fails(action, *, match: str | None = None) -> None:
    try:
        with pytest.raises(IntegrityError, match=match), transaction.atomic():
            action()
            sql("SET CONSTRAINTS ALL IMMEDIATE")
    finally:
        sql("SET CONSTRAINTS ALL DEFERRED")


def commit_ok() -> None:
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql("SET CONSTRAINTS ALL DEFERRED")


def return_line_for(order_line):
    """An approved return of the whole order line."""
    ret = apps.get_model("orders", "CustomerReturn").objects.create(
        order_id=order_line.order_id,
        status="approved",
        origin="portal",
        reason="other",
        entry_key=uuid.uuid4(),
    )
    return apps.get_model("orders", "CustomerReturnLine").objects.create(
        customer_return=ret,
        order_line=order_line,
        variant_id=order_line.variant_id,
        qty=order_line.qty,
    )


def sold(variant, make_lot, qty: int = 2) -> OrderLineLot:
    """A lot of 5, `qty` of them sold to one order line."""
    lot = make_lot(variant, 5)
    line = _order_line(variant, qty)
    StockLot.objects.filter(pk=lot.pk).update(qty_left=F("qty_left") - qty)
    VariantStock.objects.filter(pk=variant.pk).update(on_hand=F("on_hand") - qty)
    record(
        kind=MovementKind.SALE_OUT,
        variant_id=variant.pk,
        on_hand_delta=-qty,
        damaged_delta=0,
        batch=uuid.uuid4(),
        user=None,
        lot_id=lot.pk,
        order_line_id=line.pk,
    )
    return OrderLineLot.objects.create(order_line=line, lot=lot, qty=qty, unit_cost=lot.unit_cost)


def movement(took: OrderLineLot, rline, kind: str, **kw) -> StockMovement:
    values = {
        "kind": kind,
        "variant_id": took.lot.variant_id,
        "on_hand_delta": 1 if kind == "customer_return" else 0,
        "damaged_delta": 0 if kind == "customer_return" else 1,
        "lot_id": took.lot_id,
        "order_line_id": took.order_line_id,
        "customer_return_line_id": rline.pk,
        "batch": uuid.uuid4(),
    }
    values.update(kw)
    return StockMovement.objects.create(**values)


def give_back(took: OrderLineLot, rline, *, qty: int = 1) -> None:
    """Back to stock: lot, counter, returned_qty and movement."""
    StockLot.objects.filter(pk=took.lot_id).update(qty_left=F("qty_left") + qty)
    VariantStock.objects.filter(pk=took.lot.variant_id).update(on_hand=F("on_hand") + qty)
    OrderLineLot.objects.filter(pk=took.pk).update(returned_qty=F("returned_qty") + qty)
    movement(took, rline, "customer_return", on_hand_delta=qty)


def damaged_lot(took: OrderLineLot, qty: int = 1) -> DamagedLot:
    return DamagedLot.objects.create(
        variant_id=took.lot.variant_id,
        lot=took.lot,
        source=DamagedSource.RETURN,
        qty_in=qty,
        qty_left=qty,
        unit_cost=took.unit_cost,
        cost_includes_vat=True,
    )


def give_back_damaged(took: OrderLineLot, rline) -> DamagedLot:
    dlot = damaged_lot(took)
    VariantStock.objects.filter(pk=took.lot.variant_id).update(damaged=F("damaged") + 1)
    OrderLineLot.objects.filter(pk=took.pk).update(returned_qty=F("returned_qty") + 1)
    movement(took, rline, "return_damaged", damaged_lot_id=dlot.pk)
    return dlot


@pytest.fixture
def took(variant, make_lot) -> OrderLineLot:
    return sold(variant, make_lot)


@pytest.fixture
def rline(took):
    return return_line_for(took.order_line)


def test_both_outcomes_pass_at_commit_and_the_checks_are_clean(took, rline, shop_settings):
    give_back(took, rline)
    give_back_damaged(took, rline)
    commit_ok()
    assert OrderLineLot.objects.get(pk=took.pk).returned_qty == 2
    assert checks.run_checks() == []


def test_returned_qty_without_a_movement_fails(took, rline):
    mine = OrderLineLot.objects.filter(pk=took.pk)
    commit_fails(lambda: mine.update(returned_qty=1), match="return movements")


def test_a_movement_without_returned_qty_fails(took, rline):
    def only_move():
        StockLot.objects.filter(pk=took.lot_id).update(qty_left=F("qty_left") + 1)
        VariantStock.objects.filter(pk=took.lot.variant_id).update(on_hand=F("on_hand") + 1)
        movement(took, rline, "customer_return")

    commit_fails(only_move, match="return movements")


def test_a_movement_for_a_lot_the_line_never_took_fails(took, rline, make_lot):
    other = make_lot(took.lot.variant, 3)

    commit_fails(
        lambda: movement(took, rline, "customer_return", lot_id=other.pk),
        match="return movements",
    )


def test_movement_must_match_its_return_line(took, rline, variant2, make_lot):
    other_line = _order_line(took.lot.variant, 1)
    for bad in ({"order_line_id": other_line.pk}, {"variant_id": variant2.pk}):
        with pytest.raises(IntegrityError, match="return line's"), transaction.atomic():
            movement(took, rline, "customer_return", **bad)


@pytest.mark.parametrize(
    ("kind", "bad"),
    [
        ("customer_return", {"on_hand_delta": -1}),
        ("customer_return", {"on_hand_delta": 0}),
        ("customer_return", {"damaged_delta": 1}),
        ("customer_return", {"lot_id": None}),
        ("customer_return", {"order_line_id": None}),
        ("customer_return", {"customer_return_line_id": None}),
        ("customer_return", {"damaged_lot_id": "dlot"}),
        ("return_damaged", {"on_hand_delta": 1}),
        ("return_damaged", {"damaged_delta": -1}),
        ("return_damaged", {"damaged_lot_id": None}),
        ("return_damaged", {"lot_id": None}),
        ("return_damaged", {"order_line_id": None}),
    ],
)
def test_movement_shapes(took, rline, kind, bad):
    with pytest.raises(IntegrityError), transaction.atomic():
        dlot = damaged_lot(took)
        values = {"damaged_lot_id": dlot.pk} if kind == "return_damaged" else {}
        values |= {k: dlot.pk if v == "dlot" else v for k, v in bad.items()}
        movement(took, rline, kind, **values)


@pytest.mark.parametrize(
    ("kind", "on_hand"), [("adjust_out", -1), ("adjust_in", 1), ("sale_out", -1)]
)
def test_older_kinds_refuse_a_customer_return_line(took, rline, kind, on_hand):
    with pytest.raises(IntegrityError, match="stk_move_shape"), transaction.atomic():
        movement(took, rline, kind, on_hand_delta=on_hand, damaged_delta=0)


class Rollback(Exception):
    pass


def found(statement: str) -> list[str]:
    out: list[str] = []
    try:
        with transaction.atomic():
            sql(statement)
            out = checks.check_customer_returns()
            raise Rollback
    except Rollback:
        pass
    return out


def test_the_check_reports_drift(took, rline):
    give_back(took, rline)
    dlot = give_back_damaged(took, rline)
    commit_ok()
    assert checks.check_customer_returns() == []
    drift = found(f"UPDATE stock_orderlinelot SET returned_qty = 0 + 2 WHERE id = {took.pk}")  # noqa: S608
    assert drift == []  # 2 is what the movements say
    sql("ALTER TABLE stock_orderlinelot DISABLE TRIGGER stock_orderlinelot_guard")
    drift = found(f"UPDATE stock_orderlinelot SET returned_qty = 1 WHERE id = {took.pk}")  # noqa: S608
    assert drift == [
        f"Order line #{took.order_line_id}, lot #{took.lot_id}: "
        "returned units differ from the return movements"
    ]
    drift = found(f"UPDATE stock_damagedlot SET qty_in = 2 WHERE id = {dlot.pk}")  # noqa: S608
    assert drift == [f"Damaged lot #{dlot.pk}: does not match its customer return movement"]


def test_the_check_reports_a_damaged_lot_without_a_movement(took):
    dlot = None
    try:
        with transaction.atomic():
            dlot = damaged_lot(took)
            assert checks.check_customer_returns() == [
                f"Damaged lot #{dlot.pk}: does not match its customer return movement"
            ]
            raise Rollback
    except Rollback:
        pass
    assert dlot is not None
    assert "check_customer_returns" in {fn.__name__ for fn in checks.registered_checks()}
