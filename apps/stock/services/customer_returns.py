"""Stock side of a customer return (plan-012): units go back into the lot they were sold from, or
into a damaged lot at the cost they left with.

Lock order: the caller (`apps/orders/services/returns_receive.py`) holds the Order lock, the
return rows and `lock_stock` for every variant; this module then takes the StockLot rows in ONE
query (variant_id, received_on, id), then the OrderLineLot rows (id), and only inserts DamagedLot
rows. Staff may run it: the cost is recorded and returned to the caller, never shown to them.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone

from ..errors import ShortStockError
from ..models import (
    DamagedLot,
    DamagedSource,
    MovementKind,
    OrderLineLot,
    StockLot,
    VariantStock,
)
from ._common import SYSTEM, Actor, check_qty, log, require_actor
from .fifo import put_back
from .movements import record

RESTOCK = "restock"
DAMAGED = "damaged"
_NOTE_MAX = 300  # StockMovement.note / DamagedLot.note


@dataclass(frozen=True)
class BackPart:
    """What came back of one return line."""

    order_line_id: int
    return_line_id: int
    variant_id: int
    restock: int
    damaged: int


@dataclass(frozen=True)
class BackLot:
    """One lot touched. `unit_cost` is owner only: it feeds the return's cost row."""

    order_line_id: int
    return_line_id: int
    lot_id: int
    outcome: str  # RESTOCK | DAMAGED
    qty: int
    unit_cost: Decimal
    cost_includes_vat: bool
    damaged_lot_id: int | None


@dataclass(frozen=True)
class _Step:
    part: BackPart
    row_id: int  # OrderLineLot
    lot_id: int
    outcome: str
    qty: int
    unit_cost: Decimal


def _plan(parts: Sequence[BackPart]) -> list[_Step]:
    """Split each part over the line's lots (id order, restock units first). Read without row
    locks; `take_back` checks the room again once the rows are locked."""
    rows: dict[int, list[OrderLineLot]] = {}
    for row in OrderLineLot.objects.filter(
        order_line_id__in=[p.order_line_id for p in parts]
    ).order_by("id"):
        rows.setdefault(row.order_line_id, []).append(row)
    lot_variant = dict(
        StockLot.objects.filter(
            pk__in=[r.lot_id for group in rows.values() for r in group]
        ).values_list("pk", "variant_id")
    )
    used: dict[int, int] = {}
    steps: list[_Step] = []
    for part in parts:
        mine = [
            r for r in rows.get(part.order_line_id, []) if lot_variant[r.lot_id] == part.variant_id
        ]
        available = sum(r.qty - r.returned_qty - used.get(r.pk, 0) for r in mine)
        if part.restock + part.damaged > available:
            raise ShortStockError(
                "More units than are left to return on this line.",
                variant_id=part.variant_id,
                available=available,
            )
        for outcome, wanted in ((RESTOCK, part.restock), (DAMAGED, part.damaged)):
            for row in mine:
                n = min(wanted, row.qty - row.returned_qty - used.get(row.pk, 0))
                if n <= 0:
                    continue
                steps.append(_Step(part, row.pk, row.lot_id, outcome, n, row.unit_cost))
                used[row.pk] = used.get(row.pk, 0) + n
                wanted -= n
    return steps


def _check_room(steps: Sequence[_Step]) -> None:
    """Lock the OrderLineLot rows and refuse if another writer used the room since `_plan`."""
    need: dict[int, int] = {}
    for step in steps:
        need[step.row_id] = need.get(step.row_id, 0) + step.qty
    locked = {
        row.pk: row
        for row in OrderLineLot.objects.select_for_update(of=("self",))
        .filter(pk__in=need)
        .order_by("id")
    }
    for step in steps:
        row = locked.get(step.row_id)
        left = row.qty - row.returned_qty if row else 0
        if need[step.row_id] > left:
            raise ShortStockError(
                "More units than are left to return on this line.",
                variant_id=step.part.variant_id,
                available=left,
            )


def take_back(
    stocks: dict[int, VariantStock],
    parts: Sequence[BackPart],
    *,
    user: Actor,
    batch: UUID,
    note: str = "",
) -> list[BackLot]:
    """Take returned units back into stock. All or nothing (one savepoint).

    The caller holds the Order lock and `stocks = lock_stock(...)` for every variant of `parts`,
    inside its transaction. `note` is copied to append-only rows: never put customer data in it.

    Raises ShortStockError (more than is left to return on a line), LockedError (restock into a
    voided lot), ValidationFailed (bad quantity), PermissionDeniedError (no portal actor).
    """
    if not connection.in_atomic_block:
        raise RuntimeError("take_back needs an open transaction")
    require_actor(user)
    for part in parts:
        check_qty(part.restock, "restock", minimum=0)
        check_qty(part.damaged, "damaged", minimum=0)
        if part.variant_id not in stocks:
            raise RuntimeError(f"take_back: variant {part.variant_id} is not locked")
    text = note.strip()[:_NOTE_MAX]
    who = None if user is SYSTEM else user
    with transaction.atomic():
        steps = _plan([p for p in parts if p.restock + p.damaged])
        if not steps:
            return []
        lots = {
            lot.pk: lot
            for lot in StockLot.objects.select_for_update(of=("self",))
            .filter(pk__in={s.lot_id for s in steps})
            .order_by("variant_id", "received_on", "id")
        }
        _check_room(steps)
        out: list[BackLot] = []
        for step in steps:
            part, stock = step.part, stocks[step.part.variant_id]
            vat = lots[step.lot_id].cost_includes_vat
            damaged_lot_id: int | None = None
            if step.outcome == RESTOCK:
                put_back(stock, step.lot_id, step.qty)
            else:
                damaged_lot_id = DamagedLot.objects.create(
                    variant_id=part.variant_id,
                    lot_id=step.lot_id,
                    source=DamagedSource.RETURN,
                    qty_in=step.qty,
                    qty_left=step.qty,
                    unit_cost=step.unit_cost,
                    cost_includes_vat=vat,
                    note=text,
                    created_by=who,
                ).pk
                VariantStock.objects.filter(pk=stock.pk).update(
                    damaged=F("damaged") + step.qty, updated_at=timezone.now()
                )
                stock.refresh_from_db()
            OrderLineLot.objects.filter(pk=step.row_id).update(
                returned_qty=F("returned_qty") + step.qty
            )
            restocked = step.outcome == RESTOCK
            record(
                kind=MovementKind.CUSTOMER_RETURN if restocked else MovementKind.RETURN_DAMAGED,
                variant_id=part.variant_id,
                on_hand_delta=step.qty if restocked else 0,
                damaged_delta=0 if restocked else step.qty,
                batch=batch,
                user=user,
                lot_id=step.lot_id,
                damaged_lot_id=damaged_lot_id,
                order_line_id=part.order_line_id,
                customer_return_line_id=part.return_line_id,
                note=text,
            )
            out.append(
                BackLot(
                    order_line_id=part.order_line_id,
                    return_line_id=part.return_line_id,
                    lot_id=step.lot_id,
                    outcome=step.outcome,
                    qty=step.qty,
                    unit_cost=step.unit_cost,
                    cost_includes_vat=vat,
                    damaged_lot_id=damaged_lot_id,
                )
            )
        log(
            user,
            "stock.customer_return",
            object_type="stock_batch",
            object_id=str(batch),
            data={
                "lots": [
                    {
                        "order_line_id": b.order_line_id,
                        "return_line_id": b.return_line_id,
                        "lot_id": b.lot_id,
                        "outcome": b.outcome,
                        "qty": b.qty,
                    }
                    for b in out
                ]
            },
        )
    return out
