"""FIFO primitives. The caller holds `lock_stock` for the variant (S: a lot is never locked
without its VariantStock lock). Counters change in ONE UPDATE statement, never by `save()`."""

from dataclasses import dataclass
from decimal import Decimal

from django.db import connection
from django.db.models import F
from django.utils import timezone

from ..errors import LockedError, ShortStockError, ValidationFailed
from ..models import MAX_QTY, StockLot, VariantStock


@dataclass(frozen=True)
class Taken:
    lot_id: int
    qty: int
    unit_cost: Decimal
    cost_includes_vat: bool


def _require_lock() -> None:
    if not connection.in_atomic_block:
        raise RuntimeError("stock primitives need an open transaction")


def take_fifo(
    stock: VariantStock,
    qty: int,
    *,
    supplier_id: int | None = None,
    from_reserved: int = 0,
) -> list[Taken]:
    """Take `qty` units from the oldest lots (`received_on`, id), spanning lots. All or nothing:
    the plan is computed under the lock before any write; short -> ShortStockError.

    `from_reserved` of the units come out of the reserved bucket (plan-005 consume passes
    `qty`); adjustments and damaged pass 0, so reserved units are never taken. The counters
    on_hand and reserved change in one statement and `stock` is refreshed.
    """
    _require_lock()
    if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= MAX_QTY:
        raise ValidationFailed(errors={"qty": ["Enter a valid quantity."]})
    free = stock.on_hand - stock.reserved
    if not 0 <= from_reserved <= min(qty, stock.reserved) or qty - from_reserved > free:
        raise ShortStockError(
            "Not enough free stock.", variant_id=stock.variant_id, available=max(free, 0)
        )
    lots = StockLot.objects.select_for_update(of=("self",)).filter(
        variant_id=stock.variant_id, qty_left__gt=0, voided_at__isnull=True
    )
    if supplier_id is not None:
        lots = lots.filter(purchase_line__purchase__supplier_id=supplier_id)
    plan: list[Taken] = []
    remaining = qty
    candidates = 0
    for lot in lots.order_by("received_on", "id"):
        candidates += lot.qty_left
        if remaining > 0:
            n = min(remaining, lot.qty_left)
            plan.append(Taken(lot.pk, n, lot.unit_cost, lot.cost_includes_vat))
            remaining -= n
    if remaining > 0:
        available = candidates if supplier_id is not None else max(free, 0)
        raise ShortStockError(
            "Not enough stock in the lots.", variant_id=stock.variant_id, available=available
        )
    for taken in plan:
        StockLot.objects.filter(pk=taken.lot_id).update(qty_left=F("qty_left") - taken.qty)
    VariantStock.objects.filter(pk=stock.pk).update(
        on_hand=F("on_hand") - qty,
        reserved=F("reserved") - from_reserved,
        updated_at=timezone.now(),
    )
    stock.refresh_from_db()
    return plan


def take_from_lot(stock: VariantStock, lot: StockLot, qty: int) -> None:
    """Take `qty` units out of ONE chosen lot (a purchase return, plan-021): not FIFO. The caller
    holds the `lock_stock` row and the lot row lock and has checked `qty <= lot.qty_left` and the
    free units. Both counters change in one statement each; `stock` and `lot` are refreshed."""
    _require_lock()
    if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= MAX_QTY:
        raise ValidationFailed(errors={"qty": ["Enter a valid quantity."]})
    if lot.variant_id != stock.variant_id or lot.qty_left < qty:
        raise ShortStockError(
            "Not enough stock in the lot.", variant_id=stock.variant_id, available=lot.qty_left
        )
    StockLot.objects.filter(pk=lot.pk).update(qty_left=F("qty_left") - qty)
    VariantStock.objects.filter(pk=stock.pk).update(
        on_hand=F("on_hand") - qty, updated_at=timezone.now()
    )
    stock.refresh_from_db()
    lot.refresh_from_db()


def put_back(stock: VariantStock, lot_id: int, qty: int) -> None:
    """Return `qty` units into the same lot (repair, return): `qty_left + qty <= qty_in`."""
    _require_lock()
    if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= MAX_QTY:
        raise ValidationFailed(errors={"qty": ["Enter a valid quantity."]})
    lot = StockLot.objects.select_for_update(of=("self",)).get(
        pk=lot_id, variant_id=stock.variant_id
    )
    if lot.voided_at is not None:
        raise LockedError("This lot was voided.")
    if lot.qty_left + qty > lot.qty_in:
        raise ValidationFailed(errors={"qty": ["More units than this lot ever held."]})
    StockLot.objects.filter(pk=lot.pk).update(qty_left=F("qty_left") + qty)
    VariantStock.objects.filter(pk=stock.pk).update(
        on_hand=F("on_hand") + qty, updated_at=timezone.now()
    )
    stock.refresh_from_db()
