"""Real-thread races for Build B (R6-R8): adjustments, damaged actions and pricing against
purchases and FIFO takes. Each test checks the invariants afterwards."""

import threading
import uuid
from decimal import Decimal

import pytest
from django.db import transaction

from apps.catalogue.models import Variant
from apps.stock.errors import ShortStockError, StaleEditError
from apps.stock.models import DamagedLot, Purchase, StockMovement, VariantStock
from apps.stock.services.adjustments import adjust_stock
from apps.stock.services.damaged import mark_damaged, repair, write_off
from apps.stock.services.fifo import take_fifo
from apps.stock.services.locks import lock_stock
from apps.stock.services.pricing import apply_suggested_price
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchases import LineInput, receive_purchase

from .purchase_helpers import edit_kwargs, receive, today
from .test_races_core import TIMEOUT, run_threads
from .test_services_adjustments import assert_consistent

pytestmark = pytest.mark.django_db(transaction=True)

NOTE = "race test"


def _remove(owner, v, qty, expected, barrier=None):
    def go():
        if barrier:
            barrier.wait(TIMEOUT)
        return adjust_stock(
            actor=owner,
            variant_id=v.pk,
            mode="remove",
            qty=qty,
            reason="lost",
            expected_on_hand=expected,
            note=NOTE,
        )

    return go


def _buy(owner, variants, qty=2, barrier=None):
    def go():
        if barrier:
            barrier.wait(TIMEOUT)
        return receive_purchase(
            actor=owner,
            entry_key=uuid.uuid4(),
            supplier_id=None,
            date=today(),
            lines=[LineInput(v.pk, qty, Decimal("2.00")) for v in variants],
        )

    return go


def test_adjust_vs_purchase_stay_consistent(shop_settings, owner, variant):
    receive(owner, (variant, 3, "1.00"))
    for _ in range(4):
        barrier = threading.Barrier(2)
        on_hand = VariantStock.objects.get(pk=variant.pk).on_hand
        removed, bought = run_threads(
            _remove(owner, variant, 1, on_hand, barrier), _buy(owner, [variant], 2, barrier)
        )
        assert isinstance(bought, tuple), bought
        # the purchase may land first: then the adjustment's expected_on_hand is stale
        assert removed is not None and (
            not isinstance(removed, Exception) or isinstance(removed, StaleEditError)
        ), removed
        assert_consistent(variant)


def test_r6_two_removes_of_the_last_unit_only_one_wins(shop_settings, owner, variant, make_lot):
    make_lot(variant, 1, "5.00")
    for _ in range(3):
        barrier = threading.Barrier(2)
        a, b = run_threads(
            _remove(owner, variant, 1, 1, barrier), _remove(owner, variant, 1, 1, barrier)
        )
        results = [a, b]
        assert sum(isinstance(r, Exception) for r in results) == 1, results
        loser = next(r for r in results if isinstance(r, Exception))
        assert isinstance(loser, (StaleEditError, ShortStockError)), loser
        assert VariantStock.objects.get(pk=variant.pk).on_hand == 0
        assert_consistent(variant)
        make_lot(variant, 1, "5.00")


def test_r6_removes_with_fresh_expected_values_never_go_negative(
    shop_settings, owner, variant, make_lot
):
    make_lot(variant, 2, "5.00")
    barrier = threading.Barrier(3)
    # all three loaded the same page (on_hand 2): at most one can succeed
    results = run_threads(*[_remove(owner, variant, 2, 2, barrier) for _ in range(3)])
    assert sum(not isinstance(r, Exception) for r in results) == 1, results
    assert all(
        isinstance(r, (StaleEditError, ShortStockError))
        for r in results
        if isinstance(r, Exception)
    )
    assert_consistent(variant)


def test_r7_mark_damaged_vs_receive_purchase_is_consistent(shop_settings, owner, variant, make_lot):
    make_lot(variant, 5, "3.00")
    for _ in range(3):
        barrier = threading.Barrier(2)
        on_hand = VariantStock.objects.get(pk=variant.pk).on_hand

        def mark(barrier=barrier, on_hand=on_hand):
            barrier.wait(TIMEOUT)
            return mark_damaged(
                actor=owner, variant_id=variant.pk, qty=1, expected_on_hand=on_hand, note=NOTE
            )

        marked, bought = run_threads(mark, _buy(owner, [variant], 2, barrier))
        assert isinstance(bought, tuple), bought
        assert isinstance(marked, (list, StaleEditError)), marked
        assert_consistent(variant)


def test_mark_damaged_vs_take_fifo_never_oversells(shop_settings, owner, variant, make_lot):
    make_lot(variant, 3, "3.00")
    barrier = threading.Barrier(2)

    def mark():
        barrier.wait(TIMEOUT)
        return mark_damaged(
            actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=3, note=NOTE
        )

    def take():
        barrier.wait(TIMEOUT)
        with transaction.atomic():
            stock = lock_stock([variant.pk])[variant.pk]
            return [t.qty for t in take_fifo(stock, 2)] and "taken"

    marked, taken = run_threads(mark, take)
    # 3 units: 2 + 2 cannot both succeed
    ok = [not isinstance(marked, Exception), taken == "taken"]
    assert sum(ok) == 1, (marked, taken)
    loser = taken if isinstance(taken, Exception) else marked
    assert isinstance(loser, (ShortStockError, StaleEditError)), loser
    # whichever won, nothing is lost: free units + damaged + taken = 3
    row = VariantStock.objects.get(pk=variant.pk)
    assert row.on_hand + row.damaged in (3, 1)
    assert StockMovement.objects.filter(variant=variant, kind="damaged_in").count() == (
        1 if ok[0] else 0
    )


def test_r8_two_write_offs_of_the_same_damaged_lot_one_409(shop_settings, owner, variant, make_lot):
    make_lot(variant, 4, "3.00")
    d = mark_damaged(actor=owner, variant_id=variant.pk, qty=3, expected_on_hand=4, note=NOTE)[0]
    barrier = threading.Barrier(2)

    def off():
        barrier.wait(TIMEOUT)
        return write_off(d.pk, actor=owner, qty=3, expected_qty_left=3, note=NOTE)

    results = run_threads(off, off)
    assert sum(isinstance(r, StaleEditError) for r in results) == 1, results
    assert sum(isinstance(r, uuid.UUID) for r in results) == 1, results
    assert DamagedLot.objects.get(pk=d.pk).qty_left == 0
    assert_consistent(variant)


def test_write_off_vs_repair_of_the_same_lot_one_wins(shop_settings, owner, variant, make_lot):
    make_lot(variant, 4, "3.00")
    d = mark_damaged(actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=4, note=NOTE)[0]
    barrier = threading.Barrier(2)

    def off():
        barrier.wait(TIMEOUT)
        return write_off(d.pk, actor=owner, qty=2, expected_qty_left=2, note=NOTE)

    def fix():
        barrier.wait(TIMEOUT)
        return repair(d.pk, actor=owner, qty=2, expected_qty_left=2, note=NOTE)

    results = run_threads(off, fix)
    assert sum(isinstance(r, StaleEditError) for r in results) == 1, results
    assert_consistent(variant)


def _mark(owner, v, expected, barrier):
    def go():
        barrier.wait(TIMEOUT)
        return mark_damaged(
            actor=owner, variant_id=v.pk, qty=1, expected_on_hand=expected, note=NOTE
        )

    return go


def test_reversed_variant_sets_do_not_deadlock(shop_settings, owner, variant, variant2, make_lot):
    make_lot(variant, 20, "2.00")
    make_lot(variant2, 20, "2.00")
    for _ in range(4):
        barrier = threading.Barrier(4)
        a = VariantStock.objects.get(pk=variant.pk).on_hand
        b = VariantStock.objects.get(pk=variant2.pk).on_hand
        results = run_threads(
            _buy(owner, [variant, variant2], 1, barrier),
            _buy(owner, [variant2, variant], 1, barrier),
            _mark(owner, variant, a, barrier),
            _mark(owner, variant2, b, barrier),
        )
        assert all(
            not isinstance(r, Exception) or isinstance(r, StaleEditError) for r in results
        ), results
        assert_consistent(variant, variant2)


def test_supplier_return_vs_update_purchase_no_deadlock(
    shop_settings, owner, variant, variant2, supplier
):
    p = receive(owner, (variant, 5, "1.00"), (variant2, 5, "1.00"), supplier_id=supplier.pk)
    kw = edit_kwargs(p)
    first, second = kw["lines"]
    barrier = threading.Barrier(2)

    def back():
        barrier.wait(TIMEOUT)
        return adjust_stock(
            actor=owner,
            variant_id=variant2.pk,
            mode="supplier",
            qty=1,
            supplier_id=supplier.pk,
            expected_on_hand=5,
            note=NOTE,
        )

    def edit():
        barrier.wait(TIMEOUT)
        return update_purchase(
            p.pk,
            actor=owner,
            **{
                **kw,
                "lines": [
                    LineEdit(first.line_id, variant.pk, 5, Decimal("1.50")),
                    LineEdit(second.line_id, variant2.pk, 5, Decimal("1.50")),
                ],
            },
        )

    results = run_threads(back, edit)
    assert isinstance(results[1], Purchase), results
    assert not isinstance(results[0], Exception) or isinstance(results[0], (StaleEditError,)), (
        results
    )
    assert_consistent(variant, variant2)


def test_price_change_vs_adjustment_both_commit(shop_settings, owner, variant, make_lot):
    make_lot(variant, 5, "2.00")
    barrier = threading.Barrier(2)

    def price():
        barrier.wait(TIMEOUT)
        return apply_suggested_price(
            variant.pk, actor=owner, price=Decimal("12.00"), expected_price=Decimal("10.00")
        )

    removed, priced = run_threads(_remove(owner, variant, 1, 5, barrier), price)
    assert isinstance(priced, Variant), priced
    assert not isinstance(removed, Exception), removed
    assert Variant.objects.get(pk=variant.pk).price == Decimal("12.00")
    assert_consistent(variant)


def test_two_price_applies_with_the_same_expected_price_one_409(shop_settings, owner, variant):
    barrier = threading.Barrier(2)

    def price(value):
        def go():
            barrier.wait(TIMEOUT)
            return apply_suggested_price(
                variant.pk, actor=owner, price=Decimal(value), expected_price=Decimal("10.00")
            )

        return go

    results = run_threads(price("12.00"), price("13.00"))
    assert sum(isinstance(r, StaleEditError) for r in results) == 1, results
    assert sum(isinstance(r, Variant) for r in results) == 1, results
