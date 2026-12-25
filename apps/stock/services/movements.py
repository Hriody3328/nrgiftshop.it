"""The one way a StockMovement row is written (rows are append-only; a DB CHECK fixes the
shape of each kind, so a wrong combination fails loudly)."""

from uuid import UUID

from ..models import MovementKind, StockMovement
from ._common import SYSTEM, Actor


def record(
    *,
    kind: str,
    variant_id: int,
    on_hand_delta: int,
    damaged_delta: int,
    batch: UUID,
    user: Actor | None,
    lot_id: int | None = None,
    damaged_lot_id: int | None = None,
    purchase_line_id: int | None = None,
    purchase_return_line_id: int | None = None,
    supplier_credit_id: int | None = None,
    order_line_id: int | None = None,
    customer_return_line_id: int | None = None,
    reason: str = "",
    note: str = "",
) -> StockMovement:
    """One row per lot touched. `batch` groups the rows of one action. Call it inside the
    transaction that changes the counters."""
    MovementKind(kind)  # unknown kind -> ValueError
    return StockMovement.objects.create(
        variant_id=variant_id,
        kind=kind,
        on_hand_delta=on_hand_delta,
        damaged_delta=damaged_delta,
        lot_id=lot_id,
        damaged_lot_id=damaged_lot_id,
        purchase_line_id=purchase_line_id,
        purchase_return_line_id=purchase_return_line_id,
        supplier_credit_id=supplier_credit_id,
        order_line_id=order_line_id,
        customer_return_line_id=customer_return_line_id,
        batch=batch,
        reason=reason,
        note=note,
        user=None if user is SYSTEM or user is None else user,
    )
