"""Stock held for orders (plan-005 V11, V25): reserve, release, consume, sell_unreserved.

The CALLER (the orders service) locks the Order row, then makes ONE `lock_stock(all variant ids)`
call and passes the returned dict as `stocks`. These functions never call `lock_stock` and never
import `apps.orders` (order lines are plain ids; the FK is a string FK).

Counters: `reserve` raises `reserved` with one F() UPDATE per variant; `release` lowers it by
the units of the rows it really flipped; `consume` lowers `on_hand` and `reserved` together
through `take_fifo(..., from_reserved=qty)`. The deferred DB trigger checks `reserved = Σ active
reservations` at COMMIT, so any drift here fails loudly.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.translation import gettext_noop

from ..errors import Msg, ReservationMissing, ShortStockError
from ..models import (
    MovementKind,
    OrderLineLot,
    ReservationStatus,
    StockReservation,
    VariantStock,
)
from . import movements
from ._common import Actor, check_qty
from .fifo import take_fifo


@dataclass(frozen=True)
class LineQty:
    order_line_id: int
    variant_id: int
    qty: int


@dataclass(frozen=True)
class LotTaken:
    order_line_id: int
    variant_id: int
    lot_id: int
    qty: int
    unit_cost: Decimal
    cost_includes_vat: bool


def _require_tx() -> None:
    if not connection.in_atomic_block:
        raise RuntimeError("stock reservations need an open transaction")


def _need(stocks: dict[int, VariantStock], variant_ids: Iterable[int]) -> None:
    """The caller must have locked every variant it touches (programming error otherwise)."""
    missing = sorted({v for v in variant_ids if v not in stocks})
    if missing:
        raise ValueError(f"variants {missing} were not locked by the caller (lock_stock)")


def _sorted_ids(order_line_ids: Iterable[int]) -> list[int]:
    return sorted({int(i) for i in order_line_ids})


def _flip(order_line_ids: list[int], status: str) -> list[tuple[int, int, int]]:
    """ACTIVE -> `status` in one statement; returns (order_line_id, variant_id, qty) of the
    rows really flipped. A row can flip only once (also guarded by a DB trigger)."""
    table = StockReservation._meta.db_table
    with connection.cursor() as cur:
        cur.execute(
            f"UPDATE {table} SET status = %s, changed_at = %s "  # noqa: S608 (table name is ours)
            "WHERE order_line_id = ANY(%s) AND status = %s "
            "RETURNING order_line_id, variant_id, qty",
            [status, timezone.now(), order_line_ids, ReservationStatus.ACTIVE],
        )
        rows = cur.fetchall()
    return sorted((int(a), int(b), int(c)) for a, b, c in rows)


def reserve(lines: Sequence[LineQty], stocks: dict[int, VariantStock]) -> None:
    """Hold the units of each line. The quantity is summed per variant first, so two lines of
    one variant cannot together pass a check that each passes alone. Short -> ShortStockError
    (409) before anything is written."""
    _require_tx()
    if not lines:
        return
    line_ids = [ln.order_line_id for ln in lines]
    if len(set(line_ids)) != len(line_ids):
        raise ValueError("an order line can be reserved only once")
    totals: dict[int, int] = defaultdict(int)
    for ln in lines:
        totals[ln.variant_id] += check_qty(ln.qty)
    _need(stocks, totals)
    for variant_id in sorted(totals):
        free = stocks[variant_id].on_hand - stocks[variant_id].reserved
        if totals[variant_id] > free:
            raise ShortStockError(
                "Not enough free stock.", variant_id=variant_id, available=max(free, 0)
            )
    StockReservation.objects.bulk_create(
        [
            StockReservation(order_line_id=ln.order_line_id, variant_id=ln.variant_id, qty=ln.qty)
            for ln in sorted(lines, key=lambda x: (x.variant_id, x.order_line_id))
        ]
    )
    now = timezone.now()
    for variant_id in sorted(totals):
        VariantStock.objects.filter(pk=stocks[variant_id].pk).update(
            reserved=F("reserved") + totals[variant_id], updated_at=now
        )
        stocks[variant_id].refresh_from_db()


def release(order_line_ids: Iterable[int], stocks: dict[int, VariantStock]) -> int:
    """Give the held units back. Idempotent: only rows still ACTIVE flip, and `reserved` falls
    by exactly their units. Returns the number of units released (0 on a repeat call)."""
    _require_tx()
    ids = _sorted_ids(order_line_ids)
    if not ids:
        return 0
    with transaction.atomic():
        flipped = _flip(ids, ReservationStatus.RELEASED)
        _need(stocks, (v for _, v, _ in flipped))  # raises inside the savepoint: rolled back
        per_variant: dict[int, int] = defaultdict(int)
        for _, variant_id, qty in flipped:
            per_variant[variant_id] += qty
        now = timezone.now()
        for variant_id in sorted(per_variant):
            VariantStock.objects.filter(pk=stocks[variant_id].pk).update(
                reserved=F("reserved") - per_variant[variant_id], updated_at=now
            )
            stocks[variant_id].refresh_from_db()
    return sum(per_variant.values())


def _write_taken(
    line: LineQty, stock: VariantStock, qty: int, from_reserved: int, user: Actor, batch: uuid.UUID
) -> list[LotTaken]:
    taken = take_fifo(stock, qty, from_reserved=from_reserved)
    out: list[LotTaken] = []
    for part in taken:
        movements.record(
            kind=MovementKind.SALE_OUT,
            variant_id=line.variant_id,
            on_hand_delta=-part.qty,
            damaged_delta=0,
            batch=batch,
            user=user,
            lot_id=part.lot_id,
            order_line_id=line.order_line_id,
        )
        OrderLineLot.objects.create(
            order_line_id=line.order_line_id,
            lot_id=part.lot_id,
            qty=part.qty,
            unit_cost=part.unit_cost,
        )
        out.append(
            LotTaken(
                line.order_line_id,
                line.variant_id,
                part.lot_id,
                part.qty,
                part.unit_cost,
                part.cost_includes_vat,
            )
        )
    return out


def consume(
    order_line_ids: Iterable[int], stocks: dict[int, VariantStock], *, user: Actor
) -> list[LotTaken]:
    """Deliver reserved lines: flip ACTIVE -> CONSUMED and take the units FIFO, `on_hand` and
    `reserved` falling together. A line without an active reservation raises ReservationMissing
    and nothing is written (the whole call is one savepoint)."""
    _require_tx()
    ids = _sorted_ids(order_line_ids)
    if not ids:
        return []
    batch = uuid.uuid4()
    out: list[LotTaken] = []
    with transaction.atomic():
        flipped = _flip(ids, ReservationStatus.CONSUMED)
        missing = sorted(set(ids) - {line_id for line_id, _, _ in flipped})
        if missing:
            raise ReservationMissing(
                Msg(gettext_noop("This order no longer holds its stock.")), order_line_ids=missing
            )
        _need(stocks, (v for _, v, _ in flipped))
        for line_id, variant_id, qty in sorted(flipped, key=lambda r: (r[1], r[0])):
            out += _write_taken(
                LineQty(line_id, variant_id, qty), stocks[variant_id], qty, qty, user, batch
            )
    return out


def sell_unreserved(
    lines: Sequence[LineQty], stocks: dict[int, VariantStock], *, user: Actor
) -> list[LotTaken]:
    """Counter sale: no reservation exists, so take FIFO with `from_reserved=0`. Units held by
    other orders are never touched (ShortStockError instead)."""
    _require_tx()
    if not lines:
        return []
    line_ids = [ln.order_line_id for ln in lines]
    if len(set(line_ids)) != len(line_ids):
        raise ValueError("an order line can be sold only once")
    _need(stocks, (ln.variant_id for ln in lines))
    batch = uuid.uuid4()
    out: list[LotTaken] = []
    with transaction.atomic():
        for ln in sorted(lines, key=lambda x: (x.variant_id, x.order_line_id)):
            check_qty(ln.qty)
            out += _write_taken(ln, stocks[ln.variant_id], ln.qty, 0, user, batch)
    return out
