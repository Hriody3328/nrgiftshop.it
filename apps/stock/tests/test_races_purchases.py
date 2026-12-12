"""Real-thread races on PostgreSQL for the purchase services (R1, R2, R4, R5, R9b). Each
thread has its own connection; `run_threads` closes it."""

import threading
import uuid
from decimal import Decimal

import pytest
from django.db import transaction
from django.db.models import Sum

from apps.stock.errors import LockedError, ShortStockError, StaleEditError
from apps.stock.models import MovementKind, Purchase, StockLot, StockMovement, VariantStock
from apps.stock.services.fifo import take_fifo
from apps.stock.services.locks import lock_stock
from apps.stock.services.movements import record
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchases import LineInput, receive_purchase, void_purchase

from .purchase_helpers import edit_kwargs, post_lines, receive, today
from .test_races_core import TIMEOUT, run_threads

pytestmark = pytest.mark.django_db(transaction=True)


def _assert_consistent(*variants) -> None:
    """Counters equal Σ lots and Σ movement deltas for every variant."""
    for v in variants:
        row = VariantStock.objects.get(pk=v.pk)
        lots = StockLot.objects.filter(variant=v).aggregate(s=Sum("qty_left"))["s"] or 0
        moved = StockMovement.objects.filter(variant=v).aggregate(s=Sum("on_hand_delta"))["s"] or 0
        assert row.on_hand == lots == moved, (row.on_hand, lots, moved)
        assert row.reserved <= row.on_hand


def _take(stocks, variant, qty, **kw) -> None:
    """What an adjustment does: take from the lots and book one movement per lot."""
    for t in take_fifo(stocks[variant.pk], qty, **kw):
        record(
            kind=MovementKind.ADJUST_OUT,
            variant_id=variant.pk,
            on_hand_delta=-t.qty,
            damaged_delta=0,
            batch=uuid.uuid4(),
            user=None,
            lot_id=t.lot_id,
        )


def _recv(actor, variant, qty, key=None):
    return receive_purchase(
        actor=actor,
        entry_key=key or uuid.uuid4(),
        supplier_id=None,
        date=today(),
        lines=[LineInput(variant.pk, qty, Decimal("2.00"))],
    )


def test_r1_same_entry_key_in_parallel_makes_one_purchase(shop_settings, staff, variant):
    key = uuid.uuid4()
    barrier = threading.Barrier(2)

    def go():
        barrier.wait(TIMEOUT)
        return _recv(staff, variant, 3, key)

    results = run_threads(go, go)
    assert all(isinstance(r, tuple) for r in results), results
    assert sorted(created for _, created in results) == [False, True]
    assert results[0][0].pk == results[1][0].pk
    assert Purchase.objects.count() == 1
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 3
    _assert_consistent(variant)


def test_r1_receive_vs_take_keeps_counters_consistent(shop_settings, owner, variant):
    receive(owner, (variant, 1, "1.00"))
    for _ in range(4):
        barrier = threading.Barrier(2)

        def take(barrier=barrier):
            barrier.wait(TIMEOUT)
            with transaction.atomic():
                _take(lock_stock([variant.pk]), variant, 1)
            return "taken"

        def buy(barrier=barrier):
            barrier.wait(TIMEOUT)
            return _recv(owner, variant, 2)

        taken, bought = run_threads(take, buy)
        assert taken == "taken" or isinstance(taken, ShortStockError)
        assert isinstance(bought, tuple)
        _assert_consistent(variant)
        receive(owner, (variant, 1, "1.00"))  # keep at least one unit for the next round


def test_r2_receive_vs_void_of_another_purchase_same_variant(shop_settings, owner, variant):
    first = receive(owner, (variant, 3, "1.00"))
    first.refresh_from_db()
    barrier = threading.Barrier(2)

    def void():
        barrier.wait(TIMEOUT)
        return void_purchase(
            first.pk, actor=owner, loaded_at=first.updated_at, reason="entered twice"
        )

    def buy():
        barrier.wait(TIMEOUT)
        return _recv(owner, variant, 2)

    voided, bought = run_threads(void, buy)
    assert isinstance(voided, Purchase) and isinstance(bought, tuple), (voided, bought)
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 2
    _assert_consistent(variant)


def test_r2_void_vs_take_exactly_one_wins(shop_settings, owner, variant):
    p = receive(owner, (variant, 1, "1.00"))
    p.refresh_from_db()
    barrier = threading.Barrier(2)

    def void():
        barrier.wait(TIMEOUT)
        return void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="entered twice")

    def take():
        barrier.wait(TIMEOUT)
        with transaction.atomic():
            _take(lock_stock([variant.pk]), variant, 1)
        return "taken"

    voided, taken = run_threads(void, take)
    won = (isinstance(voided, Purchase), taken == "taken")
    assert won in {(True, False), (False, True)}, (voided, taken)
    assert isinstance(taken, ShortStockError) if won[0] else isinstance(voided, LockedError)
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 0
    _assert_consistent(variant)


def test_r2_two_edits_with_the_same_loaded_at_one_is_409(shop_settings, owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    kw = edit_kwargs(p)
    barrier = threading.Barrier(2)

    def edit(note):
        def go():
            barrier.wait(TIMEOUT)
            return update_purchase(p.pk, actor=owner, **{**kw, "note": note})

        return go

    a, b = run_threads(edit("a"), edit("b"))
    assert sorted(type(r).__name__ for r in (a, b)) == ["Purchase", "StaleEditError"]
    assert Purchase.objects.get(pk=p.pk).note in {"a", "b"}


def test_r5_edit_vs_void_one_gets_409(shop_settings, owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    kw = edit_kwargs(p)
    line = kw["lines"][0]
    barrier = threading.Barrier(2)

    def edit():
        barrier.wait(TIMEOUT)
        return update_purchase(
            p.pk,
            actor=owner,
            **{**kw, "lines": [LineEdit(line.line_id, variant.pk, 5, line.unit_cost)]},
        )

    def void():
        barrier.wait(TIMEOUT)
        return void_purchase(p.pk, actor=owner, loaded_at=kw["loaded_at"], reason="entered twice")

    edited, voided = run_threads(edit, void)
    assert sorted(type(r).__name__ for r in (edited, voided)) in (
        ["Purchase", "StaleEditError"],
        ["LockedError", "Purchase"],
    ), (edited, voided)
    assert not isinstance(edited, Exception) or isinstance(edited, (StaleEditError, LockedError))
    _assert_consistent(variant)


def test_r4_receives_with_reversed_variant_order_do_not_deadlock(
    shop_settings, owner, variant, variant2
):
    barrier = threading.Barrier(2)

    def go(order):
        def run():
            barrier.wait(TIMEOUT)
            return receive_purchase(
                actor=owner,
                entry_key=uuid.uuid4(),
                supplier_id=None,
                date=today(),
                lines=[LineInput(v.pk, 1, Decimal("1.00")) for v in order],
            )

        return run

    for _ in range(5):
        a, b = run_threads(go([variant, variant2]), go([variant2, variant]))
        assert isinstance(a, tuple) and isinstance(b, tuple), (a, b)
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 10
    _assert_consistent(variant, variant2)


def test_r9b_supplier_filtered_take_vs_update_purchase_no_deadlock(
    shop_settings, owner, variant, variant2, supplier
):
    p = receive(owner, (variant, 5, "1.00"), (variant2, 5, "1.00"), supplier_id=supplier.pk)
    kw = edit_kwargs(p)
    first, second = kw["lines"]
    barrier = threading.Barrier(2)

    def supplier_return():
        barrier.wait(TIMEOUT)
        with transaction.atomic():
            stocks = lock_stock([variant2.pk, variant.pk])
            _take(stocks, variant, 1, supplier_id=supplier.pk)
        return "returned"

    def edit():
        barrier.wait(TIMEOUT)
        return update_purchase(
            p.pk,
            actor=owner,
            **{
                **kw,
                "lines": [
                    LineEdit(first.line_id, variant.pk, 5, Decimal("1.50")),
                    LineEdit(second.line_id, variant2.pk, 6, second.unit_cost),
                ],
            },
        )

    returned, edited = run_threads(supplier_return, edit)
    assert returned == "returned" and isinstance(edited, Purchase), (returned, edited)
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 4
    assert VariantStock.objects.get(pk=variant2.pk).on_hand == 6
    _assert_consistent(variant, variant2)
    assert post_lines(p)
