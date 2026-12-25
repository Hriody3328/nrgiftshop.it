"""plan-012 A2: `customer_returns.take_back`. Rows of `orders` are made through the app registry
(stock never imports apps.orders)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.apps import apps
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.stock import checks
from apps.stock.errors import LockedError, PermissionDeniedError, ShortStockError, ValidationFailed
from apps.stock.models import (
    DamagedLot,
    DamagedSource,
    MovementKind,
    OrderLineLot,
    StockLot,
    StockMovement,
    VariantStock,
)
from apps.stock.services.customer_returns import DAMAGED, RESTOCK, BackPart, take_back
from apps.stock.services.locks import lock_stock
from apps.stock.services.reservations import LineQty, sell_unreserved
from apps.stock.tests.reservation_helpers import _order_line

pytestmark = pytest.mark.django_db


@pytest.fixture
def sale(variant, make_lot, owner):
    """4 units sold to one line: 3 from an old lot at 6.00, 1 from a newer lot at 8.00."""
    today = timezone.localdate()
    old = make_lot(variant, 3, "6.00", today - timedelta(days=9))
    new = make_lot(variant, 5, "8.00", today, vat=False)
    line = _order_line(variant, 4)
    with transaction.atomic():
        stocks = lock_stock([variant.pk])
        sell_unreserved([LineQty(line.pk, variant.pk, 4)], stocks, user=owner)
    ret = apps.get_model("orders", "CustomerReturn").objects.create(
        order_id=line.order_id,
        status="approved",
        origin="portal",
        reason="other",
        entry_key=uuid.uuid4(),
    )
    rline = apps.get_model("orders", "CustomerReturnLine").objects.create(
        customer_return=ret, order_line=line, variant_id=variant.pk, qty=4
    )
    return line, rline, old, new


def run(line, rline, variant, restock, damaged, user, **kw):
    part = BackPart(line.pk, rline.pk, variant.pk, restock, damaged)
    kw.setdefault("batch", uuid.uuid4())
    with transaction.atomic():
        stocks = lock_stock([variant.pk])
        return take_back(stocks, [part], user=user, **kw)


def commit_ok() -> None:
    """Run the deferred triggers as COMMIT would."""
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cur.execute("SET CONSTRAINTS ALL DEFERRED")


def stock_of(variant) -> VariantStock:
    return VariantStock.objects.get(pk=variant.pk)


def left(lot: StockLot) -> int:
    return StockLot.objects.get(pk=lot.pk).qty_left


def returned(line) -> list[int]:
    rows = OrderLineLot.objects.filter(order_line_id=line.pk).order_by("id")
    return [r.returned_qty for r in rows]


def test_restock_goes_back_to_the_lots_it_was_sold_from(sale, variant, staff, shop_settings):
    line, rline, old, new = sale
    batch = uuid.uuid4()
    out = run(line, rline, variant, 4, 0, staff, batch=batch, note="back")
    commit_ok()
    assert [(b.lot_id, b.outcome, b.qty, b.unit_cost, b.damaged_lot_id) for b in out] == [
        (old.pk, RESTOCK, 3, Decimal("6.00"), None),
        (new.pk, RESTOCK, 1, Decimal("8.00"), None),
    ]
    assert [b.cost_includes_vat for b in out] == [True, False]
    assert (left(old), left(new), returned(line)) == (3, 5, [3, 1])
    assert (stock_of(variant).on_hand, stock_of(variant).damaged) == (8, 0)
    moves = StockMovement.objects.filter(batch=batch).order_by("id")
    assert [
        (m.kind, m.on_hand_delta, m.damaged_delta, m.lot_id, m.damaged_lot_id) for m in moves
    ] == [
        (MovementKind.CUSTOMER_RETURN, 3, 0, old.pk, None),
        (MovementKind.CUSTOMER_RETURN, 1, 0, new.pk, None),
    ]
    assert {(m.order_line_id, m.customer_return_line_id, m.user_id, m.note) for m in moves} == {
        (line.pk, rline.pk, staff.pk, "back")
    }
    assert checks.run_checks() == []


def test_split_restocks_first_and_damaged_keeps_the_sale_cost(sale, variant, owner, shop_settings):
    line, rline, old, new = sale
    StockLot.objects.filter(pk=old.pk).update(unit_cost=Decimal("7.50"))  # today's lot cost
    batch = uuid.uuid4()
    out = run(line, rline, variant, 2, 2, owner, batch=batch)
    commit_ok()
    assert [(b.lot_id, b.outcome, b.qty, b.unit_cost) for b in out] == [
        (old.pk, RESTOCK, 2, Decimal("6.00")),
        (old.pk, DAMAGED, 1, Decimal("6.00")),
        (new.pk, DAMAGED, 1, Decimal("8.00")),
    ]
    dlots = DamagedLot.objects.filter(source=DamagedSource.RETURN).order_by("id")
    assert [
        (d.pk, d.lot_id, d.qty_in, d.qty_left, d.unit_cost, d.cost_includes_vat) for d in dlots
    ] == [
        (out[1].damaged_lot_id, old.pk, 1, 1, Decimal("6.00"), True),
        (out[2].damaged_lot_id, new.pk, 1, 1, Decimal("8.00"), False),
    ]
    assert (left(old), left(new), returned(line)) == (2, 4, [3, 1])
    assert (stock_of(variant).on_hand, stock_of(variant).damaged) == (6, 2)
    damaged = StockMovement.objects.filter(batch=batch, kind=MovementKind.RETURN_DAMAGED)
    assert [
        (m.on_hand_delta, m.damaged_delta, m.damaged_lot_id) for m in damaged.order_by("id")
    ] == [
        (0, 1, out[1].damaged_lot_id),
        (0, 1, out[2].damaged_lot_id),
    ]
    assert checks.check_customer_returns() == []
    assert checks.check_variant_counters() == []


def test_a_second_take_back_gets_the_rest_and_then_no_room(sale, variant, staff):
    line, rline, old, new = sale
    run(line, rline, variant, 1, 1, staff)
    commit_ok()
    out = run(line, rline, variant, 2, 0, staff)
    commit_ok()
    assert [(b.lot_id, b.qty) for b in out] == [(old.pk, 1), (new.pk, 1)]
    assert returned(line) == [3, 1]
    before = StockMovement.objects.count()
    with pytest.raises(ShortStockError) as err:
        run(line, rline, variant, 1, 0, staff)
    assert (err.value.variant_id, err.value.available) == (variant.pk, 0)
    assert StockMovement.objects.count() == before
    assert checks.check_customer_returns() == []


def test_more_than_sold_writes_nothing(sale, variant, staff):
    line, rline, old, new = sale
    with pytest.raises(ShortStockError) as err:
        run(line, rline, variant, 3, 2, staff)
    assert err.value.available == 4
    assert (left(old), left(new), returned(line)) == (0, 4, [0, 0])
    assert not DamagedLot.objects.exists()


def test_two_parts_of_one_order_line_share_the_room(sale, variant, staff):
    line, rline, _, _ = sale
    part = BackPart(line.pk, rline.pk, variant.pk, 3, 0)
    with pytest.raises(ShortStockError), transaction.atomic():
        take_back(lock_stock([variant.pk]), [part, part], user=staff, batch=uuid.uuid4())
    assert returned(line) == [0, 0]


def test_room_taken_after_the_plan_is_refused(sale, variant, staff, monkeypatch):
    line, rline, old, _ = sale
    from apps.stock.services import customer_returns

    plan = customer_returns._plan

    def plan_then_lose_the_room(parts):
        steps = plan(parts)
        OrderLineLot.objects.filter(order_line_id=line.pk, lot_id=old.pk).update(
            returned_qty=F("qty")
        )
        return steps

    monkeypatch.setattr(customer_returns, "_plan", plan_then_lose_the_room)
    with pytest.raises(ShortStockError), transaction.atomic():
        run(line, rline, variant, 1, 0, staff)
    assert not DamagedLot.objects.exists()


def test_restock_into_a_voided_lot_is_locked_and_rolls_back(sale, variant, staff):
    line, rline, old, new = sale
    StockLot.objects.filter(pk=new.pk).update(qty_left=0, voided_at=timezone.now())
    before = StockMovement.objects.count()
    with pytest.raises(LockedError):
        run(line, rline, variant, 4, 0, staff)  # the old lot is written first, then refused
    assert (left(old), returned(line), StockMovement.objects.count()) == (0, [0, 0], before)
    # undo the raw void: the end-of-test invariant trigger checks the counters
    StockLot.objects.filter(pk=new.pk).update(qty_left=4, voided_at=None)


@pytest.mark.parametrize(("restock", "damaged"), [(-1, 0), (0, -1)])
def test_negative_quantities_are_refused(sale, variant, staff, restock, damaged):
    line, rline, _, _ = sale
    with pytest.raises(ValidationFailed):
        run(line, rline, variant, restock, damaged, staff)


def test_nothing_received_writes_nothing(sale, variant, staff):
    line, rline, _, _ = sale
    before = ActivityLog.objects.count()
    assert run(line, rline, variant, 0, 0, staff) == []
    assert ActivityLog.objects.count() == before


def test_a_customer_may_not_and_the_variant_must_be_locked(sale, variant, customer, staff):
    line, rline, _, _ = sale
    with pytest.raises(PermissionDeniedError):
        run(line, rline, variant, 1, 0, customer)
    part = BackPart(line.pk, rline.pk, variant.pk, 1, 0)
    with pytest.raises(RuntimeError, match="not locked"), transaction.atomic():
        take_back({}, [part], user=staff, batch=uuid.uuid4())


def test_the_log_holds_ids_and_quantities_only(sale, variant, staff):
    line, rline, _, _ = sale
    batch = uuid.uuid4()
    run(line, rline, variant, 4, 0, staff, batch=batch, note="hold@example.test")
    row = ActivityLog.objects.get(action="stock.customer_return")
    assert (row.actor_id, row.object_id) == (staff.pk, str(batch))
    keys = {"order_line_id", "return_line_id", "lot_id", "outcome", "qty"}
    assert [set(item) for item in row.data["lots"]] == [keys, keys]
    assert "hold@example.test" not in str(row.data)
    assert "6.00" not in str(row.data)
