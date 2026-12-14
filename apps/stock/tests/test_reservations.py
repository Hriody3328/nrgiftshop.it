"""plan-005 stock reservations (V11, V25): reserve, release, consume, sell_unreserved, and the
races on PostgreSQL (T04, T06, T07, lock order, deadlock). Order lines come from the app
registry through `reservation_helpers` (stock never imports orders)."""

import threading
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from unittest import mock

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models import Sum

from apps.stock import checks
from apps.stock.errors import ReservationMissing, ShortStockError
from apps.stock.models import (
    OrderLineLot,
    ReservationStatus,
    StockLot,
    StockMovement,
    StockReservation,
    VariantStock,
)
from apps.stock.services import reservations
from apps.stock.services.adjustments import adjust_stock
from apps.stock.services.locks import lock_stock
from apps.stock.services.reservations import (
    LineQty,
    consume,
    release,
    reserve,
    sell_unreserved,
)
from apps.stock.tests.reservation_helpers import _order_line

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]
TIMEOUT = 8


def line(variant, qty: int) -> LineQty:
    """A real order line (reservations point at one) wrapped as a LineQty."""
    return LineQty(_order_line(variant, qty).pk, variant.pk, qty)


def locked(*variants) -> dict[int, VariantStock]:
    return lock_stock([v.pk for v in variants])


def counters(variant) -> tuple[int, int]:
    row = VariantStock.objects.get(pk=variant.pk)
    return row.on_hand, row.reserved


def assert_invariants(*variants) -> None:
    """on_hand = Σ lot.qty_left, reserved = Σ active reservations, no check reports a problem."""
    for v in variants:
        on_hand, reserved = counters(v)
        lots = StockLot.objects.filter(variant=v).aggregate(s=Sum("qty_left"))["s"] or 0
        active = (
            StockReservation.objects.filter(variant=v, status="active").aggregate(s=Sum("qty"))["s"]
            or 0
        )
        assert on_hand == lots and reserved == active
    assert checks.run_checks() == []


def status_of(ln: LineQty) -> str:
    return StockReservation.objects.get(order_line_id=ln.order_line_id).status


# --- reserve ------------------------------------------------------------


def test_reserve_creates_active_rows_and_raises_reserved(variant, make_lot):
    make_lot(variant, 5)
    a, b = line(variant, 2), line(variant, 1)
    with transaction.atomic():
        stocks = locked(variant)
        reserve([a, b], stocks)
        assert stocks[variant.pk].reserved == 3  # the dict row is refreshed
    assert counters(variant) == (5, 3)
    assert status_of(a) == status_of(b) == "active"
    assert_invariants(variant)


def test_reserve_short_raises_and_writes_nothing(variant, make_lot):
    make_lot(variant, 2)
    a = line(variant, 3)
    with pytest.raises(ShortStockError) as err, transaction.atomic():
        reserve([a], locked(variant))
    assert err.value.available == 2 and err.value.variant_id == variant.pk
    assert counters(variant) == (2, 0)
    assert not StockReservation.objects.filter(order_line_id=a.order_line_id).exists()


def test_two_lines_of_one_variant_over_the_limit_is_a_clean_409_not_an_integrity_error(
    variant, make_lot
):
    make_lot(variant, 5)
    a, b = line(variant, 3), line(variant, 3)  # each fits alone, together they do not
    with pytest.raises(ShortStockError), transaction.atomic():
        reserve([a, b], locked(variant))
    assert counters(variant) == (5, 0)
    assert StockReservation.objects.filter(variant=variant).count() == 0


def test_reserve_needs_the_variant_to_be_locked_by_the_caller(variant, variant2, make_lot):
    make_lot(variant, 5)
    a = line(variant, 1)
    with pytest.raises(ValueError, match="not locked"), transaction.atomic():
        reserve([a], locked(variant2))


def test_the_service_module_never_takes_stock_locks_itself():
    assert not hasattr(reservations, "lock_stock")


# --- release ------------------------------------------------------------


def test_release_flips_active_and_lowers_reserved(variant, make_lot):
    make_lot(variant, 5)
    a, b = line(variant, 2), line(variant, 1)
    with transaction.atomic():
        reserve([a, b], locked(variant))
    with transaction.atomic():
        assert release([a.order_line_id], locked(variant)) == 2
    assert counters(variant) == (5, 1)
    assert status_of(a) == "released" and status_of(b) == "active"
    assert_invariants(variant)


def test_double_release_changes_nothing(variant, make_lot):
    make_lot(variant, 5)
    a = line(variant, 2)
    with transaction.atomic():
        reserve([a], locked(variant))
    with transaction.atomic():
        assert release([a.order_line_id], locked(variant)) == 2
    with transaction.atomic():
        assert release([a.order_line_id], locked(variant)) == 0
    assert counters(variant) == (5, 0)
    assert_invariants(variant)


def test_release_of_a_consumed_line_is_a_no_op(variant, make_lot, owner):
    make_lot(variant, 5)
    a = line(variant, 2)
    with transaction.atomic():
        reserve([a], locked(variant))
    with transaction.atomic():
        consume([a.order_line_id], locked(variant), user=owner)
    with transaction.atomic():
        assert release([a.order_line_id], locked(variant)) == 0
    assert counters(variant) == (3, 0) and status_of(a) == "consumed"
    assert_invariants(variant)


# --- consume ------------------------------------------------------------


def test_consume_takes_fifo_and_copies_the_unit_cost(variant, make_lot, owner):
    first = make_lot(variant, 3, "10.00")
    second = make_lot(variant, 3, "12.50")
    a = line(variant, 4)
    with transaction.atomic():
        reserve([a], locked(variant))
    with transaction.atomic():
        taken = consume([a.order_line_id], locked(variant), user=owner)
    assert [(t.lot_id, t.qty, t.unit_cost) for t in taken] == [
        (first.pk, 3, Decimal("10.00")),
        (second.pk, 1, Decimal("12.50")),
    ]
    assert all(t.order_line_id == a.order_line_id and t.variant_id == variant.pk for t in taken)
    parts = {p.lot_id: p for p in OrderLineLot.objects.filter(order_line_id=a.order_line_id)}
    assert {k: (p.qty, p.unit_cost) for k, p in parts.items()} == {
        first.pk: (3, Decimal("10.00")),
        second.pk: (1, Decimal("12.50")),
    }
    moves = StockMovement.objects.filter(kind="sale_out", order_line_id=a.order_line_id)
    assert sorted((m.lot_id, m.on_hand_delta) for m in moves) == sorted(
        [(first.pk, -3), (second.pk, -1)]
    )
    assert counters(variant) == (2, 0) and status_of(a) == "consumed"
    assert_invariants(variant)
    # a later cost change on the lot does not touch the copied cost
    StockLot.objects.filter(pk=first.pk).update(unit_cost=Decimal("99.00"))
    assert OrderLineLot.objects.get(lot=first).unit_cost == Decimal("10.00")


def test_consume_of_a_released_line_is_409_and_writes_nothing(variant, make_lot, owner):
    make_lot(variant, 5)
    a = line(variant, 2)
    with transaction.atomic():
        reserve([a], locked(variant))
    with transaction.atomic():
        release([a.order_line_id], locked(variant))
    with pytest.raises(ReservationMissing) as err, transaction.atomic():
        consume([a.order_line_id], locked(variant), user=owner)
    assert err.value.order_line_ids == [a.order_line_id]
    assert counters(variant) == (5, 0) and status_of(a) == "released"
    assert not StockMovement.objects.filter(kind="sale_out").exists()
    assert not OrderLineLot.objects.exists()


def test_consume_with_one_missing_line_leaves_the_good_one_untouched(variant, make_lot, owner):
    make_lot(variant, 5)
    good, never = line(variant, 2), line(variant, 1)  # `never` was not reserved
    with transaction.atomic():
        reserve([good], locked(variant))
    with transaction.atomic():
        with pytest.raises(ReservationMissing) as err:
            consume([good.order_line_id, never.order_line_id], locked(variant), user=owner)
        assert err.value.order_line_ids == [never.order_line_id]
        # the savepoint of consume() rolled back the flip of the good line
        assert status_of(good) == "active"
    assert counters(variant) == (5, 2)
    assert not StockMovement.objects.filter(kind="sale_out").exists()
    assert_invariants(variant)


def test_consume_twice_second_is_409(variant, make_lot, owner):
    make_lot(variant, 5)
    a = line(variant, 2)
    with transaction.atomic():
        reserve([a], locked(variant))
    with transaction.atomic():
        consume([a.order_line_id], locked(variant), user=owner)
    with pytest.raises(ReservationMissing), transaction.atomic():
        consume([a.order_line_id], locked(variant), user=owner)
    assert counters(variant) == (3, 0)
    assert StockMovement.objects.filter(kind="sale_out").count() == 1


def test_consume_uses_the_reserved_qty_of_the_row_not_the_caller(variant, make_lot, owner):
    """Two orders hold 2 + 3; consuming the first lowers reserved by 2 only."""
    make_lot(variant, 6)
    a, b = line(variant, 2), line(variant, 3)
    with transaction.atomic():
        reserve([a, b], locked(variant))
    with transaction.atomic():
        consume([a.order_line_id], locked(variant), user=owner)
    assert counters(variant) == (4, 3)
    assert_invariants(variant)


def test_t07_consume_with_a_failing_take_rolls_everything_back(variant, variant2, make_lot, owner):
    make_lot(variant, 5)
    make_lot(variant2, 5)
    a, b = line(variant, 2), line(variant2, 2)
    with transaction.atomic():
        reserve([a, b], locked(variant, variant2))
    real = reservations.take_fifo
    calls: list[int] = []

    def flaky(stock, qty, **kw):
        calls.append(stock.variant_id)
        if len(calls) == 2:  # the second variant: lots turn out short
            raise ShortStockError("lots short", variant_id=stock.variant_id, available=0)
        return real(stock, qty, **kw)

    with transaction.atomic():
        with (
            mock.patch.object(reservations, "take_fifo", side_effect=flaky),
            pytest.raises(ShortStockError),
        ):
            consume([a.order_line_id, b.order_line_id], locked(variant, variant2), user=owner)
        # the first variant's write was undone with the savepoint
        assert status_of(a) == status_of(b) == "active"
        assert counters(variant) == (5, 2) and counters(variant2) == (5, 2)
        assert not StockMovement.objects.filter(kind="sale_out").exists()
        assert not OrderLineLot.objects.exists()
    assert_invariants(variant, variant2)


def test_delivering_lines_in_descending_variant_order_with_one_lock_call(
    variant, variant2, make_lot, owner
):
    """Variant ids [high, low]: ONE lock_stock call, consume sorts itself: no LockOrderError."""
    make_lot(variant, 3)
    make_lot(variant2, 3)
    low, high = sorted([variant, variant2], key=lambda v: v.pk)
    hi_line, lo_line = line(high, 1), line(low, 1)
    with transaction.atomic():
        stocks = lock_stock([high.pk, low.pk])
        reserve([hi_line, lo_line], stocks)
    with transaction.atomic():
        stocks = lock_stock([high.pk, low.pk])
        taken = consume([hi_line.order_line_id, lo_line.order_line_id], stocks, user=owner)
    assert [t.variant_id for t in taken] == [low.pk, high.pk]
    assert_invariants(low, high)


# --- sell_unreserved (counter sale) --------------------------------------


def test_sell_unreserved_takes_free_units(variant, make_lot, owner):
    lot = make_lot(variant, 5, "8.00")
    a = line(variant, 2)
    with transaction.atomic():
        taken = sell_unreserved([a], locked(variant), user=owner)
    assert [(t.lot_id, t.qty, t.unit_cost) for t in taken] == [(lot.pk, 2, Decimal("8.00"))]
    assert counters(variant) == (3, 0)
    assert not StockReservation.objects.filter(order_line_id=a.order_line_id).exists()
    assert OrderLineLot.objects.get(order_line_id=a.order_line_id).unit_cost == Decimal("8.00")
    assert_invariants(variant)


def test_counter_sale_cannot_drain_units_reserved_by_another_order(variant, make_lot, owner):
    make_lot(variant, 5)
    online = line(variant, 5)
    with transaction.atomic():
        reserve([online], locked(variant))
    assert counters(variant) == (5, 5)
    store = line(variant, 2)
    with pytest.raises(ShortStockError) as err, transaction.atomic():
        sell_unreserved([store], locked(variant), user=owner)
    assert err.value.available == 0
    assert counters(variant) == (5, 5) and status_of(online) == "active"
    assert not StockMovement.objects.filter(kind="sale_out").exists()
    assert_invariants(variant)


def test_counter_sale_of_two_lines_of_one_variant_is_checked_together(variant, make_lot, owner):
    make_lot(variant, 3)
    a, b = line(variant, 2), line(variant, 2)
    with pytest.raises(ShortStockError), transaction.atomic():
        sell_unreserved([a, b], locked(variant), user=owner)
    assert counters(variant) == (3, 0)
    assert not OrderLineLot.objects.exists()


def test_a_second_active_reservation_for_one_line_is_a_db_error(variant, make_lot):
    """The reserve path never does it; the one-per-line rule is a DB constraint."""
    make_lot(variant, 5)
    a = line(variant, 1)
    with transaction.atomic():
        reserve([a], locked(variant))
    with pytest.raises(IntegrityError), transaction.atomic():
        StockReservation.objects.create(
            order_line_id=a.order_line_id, variant=variant, qty=1, status=ReservationStatus.ACTIVE
        )


# --- races (real threads, PostgreSQL) -------------------------------------


def run_threads(*fns: Callable[[], Any]) -> list[Any]:
    out: list[Any] = [None] * len(fns)

    def worker(i: int, fn: Callable[[], Any]) -> None:
        try:
            out[i] = fn()
        except Exception as exc:
            out[i] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(TIMEOUT)
        assert not t.is_alive(), "thread hung: deadlock?"
    return out


race = pytest.mark.django_db(transaction=True)


@race
def test_t04_two_buyers_for_the_last_unit_one_wins(variant, make_lot):
    make_lot(variant, 1)
    a, b = line(variant, 1), line(variant, 1)
    barrier = threading.Barrier(2)

    def buy(ln: LineQty) -> Callable[[], str]:
        def run() -> str:
            barrier.wait(TIMEOUT)
            with transaction.atomic():
                reserve([ln], lock_stock([variant.pk]))
            return "ok"

        return run

    results = run_threads(buy(a), buy(b))
    assert sorted(type(r).__name__ for r in results) == ["ShortStockError", "str"]
    assert counters(variant) == (1, 1)
    assert StockReservation.objects.filter(variant=variant).count() == 1
    assert_invariants(variant)


@race
def test_parallel_reversed_variant_sets_do_not_deadlock(variant, variant2, make_lot, owner):
    make_lot(variant, 10)
    make_lot(variant2, 10)
    a1, a2 = line(variant, 2), line(variant2, 2)
    b1, b2 = line(variant, 3), line(variant2, 3)
    barrier = threading.Barrier(2)

    def work(first, second, ids: list[int]) -> Callable[[], str]:
        def run() -> str:
            barrier.wait(TIMEOUT)
            with transaction.atomic():
                stocks = lock_stock(ids)  # the caller's one call; ids come in reversed order
                reserve([first, second], stocks)
                time.sleep(0.2)
            with transaction.atomic():
                consume([first.order_line_id, second.order_line_id], lock_stock(ids), user=owner)
            return "ok"

        return run

    ids = [variant.pk, variant2.pk]
    results = run_threads(work(a1, a2, ids), work(b2, b1, ids[::-1]))
    assert results == ["ok", "ok"]
    assert counters(variant) == (5, 0) and counters(variant2) == (5, 0)
    assert_invariants(variant, variant2)


@race
def test_t06_adjustment_racing_a_reservation_stays_consistent(variant, make_lot, owner):
    make_lot(variant, 5)
    a = line(variant, 3)
    holding = threading.Event()

    def buyer() -> str:
        with transaction.atomic():
            stocks = lock_stock([variant.pk])
            holding.set()
            time.sleep(0.5)  # the adjustment has to wait for the lock
            reserve([a], stocks)
        return "reserved"

    def adjuster() -> Any:
        assert holding.wait(TIMEOUT)
        return adjust_stock(
            actor=owner,
            variant_id=variant.pk,
            mode="remove",
            expected_on_hand=5,
            note="lost in the shop",
            qty=4,
            reason="lost",
        )

    bought, adjusted = run_threads(buyer, adjuster)
    assert bought == "reserved"
    # 5 on hand, 3 reserved: only 2 are free, so removing 4 is refused (never takes reserved units)
    assert isinstance(adjusted, ShortStockError)
    assert counters(variant) == (5, 3)
    assert_invariants(variant)
