"""T4 lock_stock, T5 FIFO primitives, record()."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.catalogue.models import Variant
from apps.stock.errors import (
    LockedError,
    LockOrderError,
    ShortStockError,
    ValidationFailed,
)
from apps.stock.models import StockLot, StockMovement, VariantStock
from apps.stock.services.fifo import put_back, take_fifo
from apps.stock.services.locks import lock_stock
from apps.stock.services.movements import record
from apps.stock.tests.reservation_helpers import hold_stock, settle_held

pytestmark = pytest.mark.django_db


def total(taken) -> Decimal:
    return sum((t.unit_cost * t.qty for t in taken), Decimal("0"))


# --- lock_stock ---------------------------------------------------------


def test_lock_stock_returns_rows_sorted_and_deduplicated(variant, variant2):
    ids = [variant2.pk, variant.pk, variant.pk]
    with transaction.atomic():
        rows = lock_stock(ids)
    assert list(rows) == sorted({variant.pk, variant2.pk})
    assert all(isinstance(r, VariantStock) for r in rows.values())


def test_lock_stock_creates_a_missing_row(variant):
    VariantStock.objects.filter(pk=variant.pk).delete()
    with transaction.atomic():
        rows = lock_stock([variant.pk])
    assert rows[variant.pk].on_hand == 0
    assert VariantStock.objects.filter(pk=variant.pk).exists()


def test_lock_stock_refuses_a_deleted_variant_and_creates_no_row(variant):
    gone = variant.pk
    VariantStock.objects.filter(pk=gone).delete()
    Variant.objects.filter(pk=gone).delete()
    with pytest.raises(ValidationFailed) as err, transaction.atomic():
        lock_stock([gone])
    assert "variant" in err.value.errors
    assert not VariantStock.objects.filter(pk=gone).exists()


def test_lock_stock_needs_a_transaction_and_ids(variant):
    with pytest.raises(ValueError, match="at least one"), transaction.atomic():
        lock_stock([])


def test_lock_order_guard(variant, variant2):
    low, high = sorted([variant.pk, variant2.pk])
    with transaction.atomic():
        lock_stock([high])
        lock_stock([high])  # re-locking a held id is fine
        with pytest.raises(LockOrderError):
            lock_stock([low])  # lower than a held id
    with transaction.atomic():  # ascending across calls is fine
        lock_stock([low])
        lock_stock([high])
    with transaction.atomic():  # one call with both is always fine
        lock_stock([high, low])


def test_lock_stock_uses_few_queries(variant, variant2, django_assert_max_num_queries):
    with transaction.atomic(), django_assert_max_num_queries(6):
        lock_stock([variant.pk, variant2.pk])


# --- take_fifo ----------------------------------------------------------


def _take(variant, qty, **kw):
    with transaction.atomic():
        stock = lock_stock([variant.pk])[variant.pk]
        return take_fifo(stock, qty, **kw), stock


def test_fifo_spans_lots_oldest_first(variant, make_lot):
    day = date(2026, 3, 1)
    first = make_lot(variant, 3, "10.00", day)
    second = make_lot(variant, 4, "12.00", day + timedelta(days=1))
    taken, stock = _take(variant, 5)
    assert [(t.lot_id, t.qty) for t in taken] == [(first.pk, 3), (second.pk, 2)]
    assert total(taken) == Decimal("54.00")  # 3 @ 10 + 2 @ 12
    assert (stock.on_hand,) == (2,)
    assert StockLot.objects.get(pk=first.pk).qty_left == 0
    assert StockLot.objects.get(pk=second.pk).qty_left == 2


def test_fifo_order_is_received_on_then_id_even_when_backdated(variant, make_lot):
    newer = make_lot(variant, 2, "12.00", date(2026, 3, 5))
    backdated = make_lot(variant, 2, "9.00", date(2026, 3, 1))  # created later, older stock
    same_day = make_lot(variant, 2, "8.00", date(2026, 3, 1))  # tie: lower id first
    taken, _ = _take(variant, 6)
    assert [t.lot_id for t in taken] == [backdated.pk, same_day.pk, newer.pk]


def test_short_take_raises_and_writes_nothing(variant, make_lot):
    lot = make_lot(variant, 3)
    with pytest.raises(ShortStockError) as err:
        _take(variant, 4)
    assert err.value.available == 3 and err.value.variant_id == variant.pk
    assert StockLot.objects.get(pk=lot.pk).qty_left == 3
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 3


def test_voided_and_empty_lots_are_skipped(variant, make_lot):
    voided = make_lot(variant, 2, "1.00", date(2026, 1, 1))
    live = make_lot(variant, 2, "2.00", date(2026, 1, 2))
    with transaction.atomic():
        lock_stock([variant.pk])
        StockLot.objects.filter(pk=voided.pk).update(qty_left=0, voided_at=timezone.now())
        VariantStock.objects.filter(pk=variant.pk).update(on_hand=F("on_hand") - 2)
    taken, _ = _take(variant, 2)
    assert [t.lot_id for t in taken] == [live.pk]


def test_supplier_filter_takes_only_that_suppliers_lots(variant, supplier, make_lot):
    from apps.stock.models import Supplier

    other = Supplier.objects.create(name="Altro")
    make_lot(variant, 5, "1.00", date(2026, 1, 1), supplier=other)
    mine = make_lot(variant, 3, "2.00", date(2026, 1, 2), supplier=supplier)
    taken, _ = _take(variant, 3, supplier_id=supplier.pk)
    assert [t.lot_id for t in taken] == [mine.pk]
    with pytest.raises(ShortStockError) as err:
        _take(variant, 1, supplier_id=supplier.pk)  # that supplier's lots are empty now
    assert err.value.available == 0


def test_take_never_touches_reserved_units(variant, make_lot):
    make_lot(variant, 4)
    hold_stock(variant, 3)
    with pytest.raises(ShortStockError):
        _take(variant, 2)  # only 1 free
    taken, stock = _take(variant, 1)
    assert taken and (stock.on_hand, stock.reserved) == (3, 3)


def test_take_from_reserved(variant, make_lot):
    lot = make_lot(variant, 2)
    held = hold_stock(variant, 2)
    taken, stock = _take(variant, 2, from_reserved=2)
    settle_held(held)
    assert [(t.lot_id, t.qty) for t in taken] == [(lot.pk, 2)]
    assert (stock.on_hand, stock.reserved) == (0, 0)


def test_take_from_reserved_rules(variant, make_lot):
    make_lot(variant, 2)
    held = hold_stock(variant, 2, parts=2)
    with pytest.raises(ShortStockError):
        _take(variant, 1)  # on_hand 2, reserved 2: nothing free
    with pytest.raises(ShortStockError):
        _take(variant, 1, from_reserved=2)  # more than qty
    with pytest.raises(ShortStockError):
        _take(variant, 3, from_reserved=3)
    with pytest.raises(ShortStockError):
        _take(variant, 1, from_reserved=-1)
    taken, stock = _take(variant, 1, from_reserved=1)  # one reserved unit consumed
    settle_held(held[:1])
    assert (stock.on_hand, stock.reserved) == (1, 1) and len(taken) == 1


def test_take_mixes_free_and_reserved(variant, make_lot):
    make_lot(variant, 5)
    VariantStock.objects.filter(pk=variant.pk).update(reserved=2)
    _, stock = _take(variant, 4, from_reserved=2)  # 2 reserved + 2 free
    assert (stock.on_hand, stock.reserved) == (1, 0)


@pytest.mark.parametrize("qty", [0, -1, 100_000, True, 1.5])
def test_take_refuses_bad_quantities(variant, make_lot, qty):
    make_lot(variant, 3)
    with pytest.raises(ValidationFailed):
        _take(variant, qty)


# --- put_back -----------------------------------------------------------


def test_put_back_returns_units_to_the_same_lot(variant, make_lot):
    lot = make_lot(variant, 4)
    with transaction.atomic():
        stock = lock_stock([variant.pk])[variant.pk]
        take_fifo(stock, 3)
        put_back(stock, lot.pk, 2)
    assert StockLot.objects.get(pk=lot.pk).qty_left == 3
    assert VariantStock.objects.get(pk=variant.pk).on_hand == 3


def test_put_back_is_bounded_by_qty_in(variant, make_lot):
    lot = make_lot(variant, 4)
    with pytest.raises(ValidationFailed), transaction.atomic():
        stock = lock_stock([variant.pk])[variant.pk]
        put_back(stock, lot.pk, 1)  # lot is already full


def test_put_back_refuses_a_voided_lot_and_a_foreign_lot(variant, variant2, make_lot):
    lot = make_lot(variant, 2)
    other = make_lot(variant2, 2)
    with pytest.raises(StockLot.DoesNotExist), transaction.atomic():
        stock = lock_stock([variant.pk])[variant.pk]
        put_back(stock, other.pk, 1)
    with transaction.atomic():
        stock = lock_stock([variant.pk])[variant.pk]
        take_fifo(stock, 2)
        StockLot.objects.filter(pk=lot.pk).update(voided_at=timezone.now())
        with pytest.raises(LockedError):
            put_back(stock, lot.pk, 1)
        StockLot.objects.filter(pk=lot.pk).update(voided_at=None)


def test_primitives_accept_a_stock_row_fetched_by_the_caller(variant, make_lot):
    lot = make_lot(variant, 2)
    stock = VariantStock.objects.get(pk=variant.pk)
    with transaction.atomic():
        take_fifo(stock, 1)
        put_back(stock, lot.pk, 1)


# --- record -------------------------------------------------------------


def test_record_writes_one_movement(owner, variant, make_lot):
    lot = make_lot(variant, 3)
    batch = uuid.uuid4()
    move = record(
        kind="adjust_out",
        variant_id=variant.pk,
        on_hand_delta=-1,
        damaged_delta=0,
        batch=batch,
        user=owner,
        lot_id=lot.pk,
        reason="lost",
        note="dropped",
    )
    row = StockMovement.objects.get(pk=move.pk)
    assert (row.kind, row.user_id, row.batch, row.reason) == ("adjust_out", owner.pk, batch, "lost")


def test_record_system_user_is_null_and_unknown_kind_refused(variant, make_lot):
    from apps.accounts.actors import SYSTEM

    lot = make_lot(variant, 3)
    move = record(
        kind="adjust_in",
        variant_id=variant.pk,
        on_hand_delta=1,
        damaged_delta=0,
        batch=uuid.uuid4(),
        user=SYSTEM,
        lot_id=lot.pk,
    )
    assert move.user_id is None
    with pytest.raises(ValueError, match="nonsense"):
        record(
            kind="nonsense",
            variant_id=variant.pk,
            on_hand_delta=1,
            damaged_delta=0,
            batch=uuid.uuid4(),
            user=SYSTEM,
        )


@transaction.atomic
def _decorated_lock(ids):
    lock_stock(ids)


def test_lock_order_guard_with_a_bare_atomic_decorator(variant, variant2):
    low, high = sorted([variant.pk, variant2.pk])
    _decorated_lock([high])
    _decorated_lock([low])  # a later transaction through the same Atomic object
    with transaction.atomic():
        lock_stock([high])
        with pytest.raises(LockOrderError):
            _decorated_lock([low])  # nested in the same transaction: still guarded
