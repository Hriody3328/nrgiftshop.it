"""Real-thread races on PostgreSQL (R3, R4, R9 and the last-unit race). Each thread has its
own connection and closes it when done."""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from django.db import connection, transaction
from django.db.models import F

from apps.catalogue.errors import InUseError
from apps.catalogue.models import Variant
from apps.catalogue.services import bulk, variants
from apps.stock.errors import ShortStockError, ValidationFailed
from apps.stock.models import StockLot, VariantStock
from apps.stock.services.fifo import take_fifo
from apps.stock.services.locks import lock_stock

pytestmark = pytest.mark.django_db(transaction=True)

TIMEOUT = 8


def run_threads(*fns: Callable[[], Any]) -> list[Any]:
    """Run each function in a thread; return its result or the exception it raised."""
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


def test_r3_purchase_first_then_delete_is_refused(
    shop_settings, owner, make_product, extra_variant
):
    product = make_product("Rosa")
    other = extra_variant(product)  # a spare, deletable variant
    started = threading.Event()

    def purchase() -> str:
        with transaction.atomic():
            stock = lock_stock([other.pk])[other.pk]
            started.set()
            time.sleep(0.6)  # the delete has to wait for this lock
            StockLot.objects.create(
                variant_id=other.pk,
                source="adjustment",
                received_on="2026-01-01",
                qty_in=2,
                qty_left=2,
                unit_cost="1.00",
                cost_includes_vat=True,
            )
            VariantStock.objects.filter(pk=stock.pk).update(on_hand=2)
        return "ok"

    def delete() -> None:
        assert started.wait(TIMEOUT)
        variants.delete_variant(Variant.objects.get(pk=other.pk), actor=owner)

    bought, deleted = run_threads(purchase, delete)
    assert bought == "ok" and isinstance(deleted, InUseError)
    assert Variant.objects.filter(pk=other.pk).exists()


def test_r3_delete_first_then_purchase_gets_422_and_leaves_no_row(
    shop_settings, make_product, extra_variant
):
    product = make_product("Rosa")
    other = extra_variant(product)
    started = threading.Event()

    def delete() -> str:
        with transaction.atomic():
            lock_stock([other.pk])
            started.set()
            time.sleep(0.6)
            Variant.objects.filter(pk=other.pk).delete()  # cascades the zero stock row
        return "ok"

    def purchase() -> None:
        assert started.wait(TIMEOUT)
        with transaction.atomic():
            lock_stock([other.pk])

    deleted, bought = run_threads(delete, purchase)
    assert deleted == "ok"
    assert isinstance(bought, ValidationFailed) and "variant" in bought.errors
    assert not VariantStock.objects.filter(variant_id=other.pk).exists()
    assert not Variant.objects.filter(pk=other.pk).exists()


def test_r4_reversed_variant_sets_do_not_deadlock(shop_settings, make_product):
    a = make_product("A").variants.get()
    b = make_product("B").variants.get()
    barrier = threading.Barrier(2)

    def take(ids: list[int]) -> str:
        barrier.wait(TIMEOUT)
        with transaction.atomic():
            lock_stock(ids)
            time.sleep(0.2)
        return "ok"

    first, second = run_threads(lambda: take([a.pk, b.pk]), lambda: take([b.pk, a.pk]))
    assert (first, second) == ("ok", "ok")


def _price_vs_stock_round(owner, token: str, ids: list[int]) -> list[Any]:
    barrier = threading.Barrier(2)

    def price() -> int:
        barrier.wait(TIMEOUT)
        return bulk.apply_price_change(token, actor=owner)

    def stock() -> str:
        barrier.wait(TIMEOUT)
        with transaction.atomic():
            rows = lock_stock(ids)
            for vid in ids:  # new lots: their deferred FK checks need the Variant rows at commit
                StockLot.objects.create(
                    variant_id=vid,
                    source="adjustment",
                    received_on="2026-01-01",
                    qty_in=1,
                    qty_left=1,
                    unit_cost="1.00",
                    cost_includes_vat=True,
                )
            VariantStock.objects.filter(pk__in=rows).update(on_hand=F("on_hand") + 1)
        return "ok"

    return run_threads(price, stock)


def test_r9_bulk_price_change_vs_reversed_stock_lock(shop_settings, owner, make_product):
    pa, pb = make_product("A"), make_product("B")
    a, b = pa.variants.get(), pb.variants.get()
    for round_no in range(8):
        preview = bulk.preview_price_change(
            [pa.pk, pb.pk], mode="amount", value="1.00", actor=owner
        )
        assert preview.token
        result = _price_vs_stock_round(owner, preview.token, [b.pk, a.pk])
        assert result == [2, "ok"], round_no


def test_two_takers_of_the_last_unit_one_gets_short_stock(shop_settings, make_product, make_lot):
    variant = make_product("A").variants.get()
    make_lot(variant, 1)
    barrier = threading.Barrier(2)

    def take() -> str:
        barrier.wait(TIMEOUT)
        with transaction.atomic():
            stock = lock_stock([variant.pk])[variant.pk]
            take_fifo(stock, 1)
        return "ok"

    results = run_threads(take, take)
    assert sorted(type(r).__name__ for r in results) == ["ShortStockError", "str"]
    assert isinstance(next(r for r in results if not isinstance(r, str)), ShortStockError)
    row = VariantStock.objects.get(pk=variant.pk)
    assert row.on_hand == 0 and StockLot.objects.get(variant=variant).qty_left == 0


@transaction.atomic
def _decorated_lock(ids: list[int]) -> None:
    """One shared `Atomic` instance for every call (a bare decorator)."""
    lock_stock(ids)


def test_guard_state_does_not_leak_between_transactions_of_a_decorated_function(variant, variant2):
    low, high = sorted([variant.pk, variant2.pk])
    _decorated_lock([high])
    _decorated_lock([low])  # a new transaction: must not see the ids of the first one
    _decorated_lock([high])


def test_guard_state_is_per_thread(variant, variant2):
    low, high = sorted([variant.pk, variant2.pk])
    held = threading.Event()
    done = threading.Event()

    def main_side() -> str:
        with transaction.atomic():
            lock_stock([high])
            held.set()
            assert done.wait(TIMEOUT)
        return "ok"

    def other_side() -> str:
        assert held.wait(TIMEOUT)
        try:
            _decorated_lock([low])  # another connection: its own held set
        finally:
            done.set()
        return "ok"

    assert run_threads(main_side, other_side) == ["ok", "ok"]
