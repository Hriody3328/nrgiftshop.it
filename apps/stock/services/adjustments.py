"""Owner stock adjustments (F8): count, add, remove, return to supplier.

Every mode runs under `lock_stock`, re-reads the owner after the lock (S1), checks the
`expected_on_hand` the form was loaded with (a repeated or stale POST is a 409, never a second
write), writes one movement per lot touched (one shared `batch`) and one ActivityLog row. Units
that are reserved are never taken (take_fifo with from_reserved=0).
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.catalogue.models import Variant
from apps.shop.selectors import get_settings

from ..errors import AlreadySavedError, StaleEditError, ValidationFailed
from ..models import (
    LotSource,
    MovementKind,
    StockLot,
    StockMovement,
    Supplier,
    SupplierCredit,
    VariantStock,
)
from ._common import (
    SYSTEM,
    Actor,
    check_credit,
    check_qty,
    check_unit_cost,
    fresh_actor,
    log,
    require_owner,
)
from .fifo import Taken, take_fifo
from .locks import lock_stock
from .movements import record
from .purchases import adjust_on_hand

Mode = Literal["count", "add", "remove", "supplier"]
MODES = ("count", "add", "remove", "supplier")
REMOVE_REASONS = ("gift", "sample", "lost", "other")
_WHAT = "Adjusting stock"


def clean_note(note: str) -> str:
    """A note is always required: 3 to 300 characters (it stays on the movement rows, S7)."""
    text = (note or "").strip()
    if not 3 <= len(text) <= 300:
        raise ValidationFailed(
            errors={"note": [gettext_noop("Write a note of 3 to 300 characters.")]}
        )
    return text


@dataclass
class _Outcome:
    lots: list[tuple[int, int]] = field(default_factory=list)  # (lot_id, qty) per lot touched
    credit_id: int | None = None
    reason: str = ""


@dataclass(frozen=True)
class _Ctx:
    stock: VariantStock
    who: Actor
    batch: UUID
    note: str


def _add_lot(ctx: _Ctx, qty: int, unit_cost: Decimal, reason: str) -> _Outcome:
    """A new adjustment lot: received today, IVA mode of the current setting (L4)."""
    lot = StockLot.objects.create(
        variant_id=ctx.stock.variant_id,
        source=LotSource.ADJUSTMENT,
        received_on=timezone.localdate(),
        qty_in=qty,
        qty_left=qty,
        unit_cost=unit_cost,
        cost_includes_vat=get_settings().purchase_rates_include_vat,
    )
    adjust_on_hand(ctx.stock.variant_id, qty)
    record(
        kind=MovementKind.ADJUST_IN,
        variant_id=ctx.stock.variant_id,
        on_hand_delta=qty,
        damaged_delta=0,
        batch=ctx.batch,
        user=ctx.who,
        lot_id=lot.pk,
        reason=reason,
        note=ctx.note,
    )
    return _Outcome(lots=[(lot.pk, qty)], reason=reason)


def _book_out(
    ctx: _Ctx, taken: list[Taken], kind: str, reason: str, credit_id: int | None = None
) -> _Outcome:
    for t in taken:
        record(
            kind=kind,
            variant_id=ctx.stock.variant_id,
            on_hand_delta=-t.qty,
            damaged_delta=0,
            batch=ctx.batch,
            user=ctx.who,
            lot_id=t.lot_id,
            supplier_credit_id=credit_id,
            reason=reason,
            note=ctx.note,
        )
    return _Outcome(lots=[(t.lot_id, t.qty) for t in taken], credit_id=credit_id, reason=reason)


def refuse_replay(batch: UUID | None) -> None:
    """A one-time `batch` that already wrote movements is a replayed POST (even when on_hand has
    since returned to the expected value): AlreadySavedError, nothing written. Call it after
    `lock_stock`, so two concurrent posts of one batch are serialised."""
    if batch is not None and StockMovement.objects.filter(batch=batch).exists():
        raise AlreadySavedError(gettext_noop("Already saved."))


def _latest_cost(variant_id: int) -> Decimal | None:
    """Unit cost of the latest non-voided PURCHASE lot in the CURRENT IVA mode (L4). Lots in the
    other mode are never used: their cost is not comparable (Q23), so the owner types it."""
    return (
        StockLot.objects.filter(
            variant_id=variant_id,
            source=LotSource.PURCHASE,
            voided_at__isnull=True,
            cost_includes_vat=get_settings().purchase_rates_include_vat,
        )
        .order_by("-received_on", "-id")
        .values_list("unit_cost", flat=True)
        .first()
    )


def _do_add(ctx: _Ctx, qty: int | None, unit_cost: Decimal | None, reason: str) -> _Outcome:
    n = check_qty(qty, "qty")  # type: ignore[arg-type]
    if unit_cost is None:
        raise ValidationFailed(errors={"unit_cost": [gettext_noop("Enter the unit cost.")]})
    return _add_lot(ctx, n, check_unit_cost(unit_cost), reason)


def _do_remove(ctx: _Ctx, qty: int | None, reason: str) -> _Outcome:
    n = check_qty(qty, "qty")  # type: ignore[arg-type]
    if reason not in REMOVE_REASONS:
        raise ValidationFailed(errors={"reason": [gettext_noop("Choose a reason.")]})
    return _book_out(ctx, take_fifo(ctx.stock, n), MovementKind.ADJUST_OUT, reason)


def _do_count(ctx: _Ctx, counted: int | None, unit_cost: Decimal | None) -> _Outcome:
    """Type the counted quantity: down = remove, up = add (cost: given, else the latest lot's)."""
    n = check_qty(counted, "counted", minimum=0)  # type: ignore[arg-type]
    delta = n - ctx.stock.on_hand
    if delta == 0:
        raise ValidationFailed(
            errors={"counted": [gettext_noop("The counted quantity equals the stock.")]}
        )
    if delta < 0:
        return _book_out(ctx, take_fifo(ctx.stock, -delta), MovementKind.ADJUST_OUT, "count")
    cost = unit_cost if unit_cost is not None else _latest_cost(ctx.stock.variant_id)
    if cost is None:
        raise ValidationFailed(errors={"unit_cost": [gettext_noop("Enter the unit cost.")]})
    return _add_lot(ctx, delta, check_unit_cost(cost), "count")


def _do_supplier(
    ctx: _Ctx, qty: int | None, supplier_id: int | None, credit_amount: Decimal | None
) -> _Outcome:
    """Return units to a supplier, taken from that supplier's lots; the credit defaults to cost."""
    n = check_qty(qty, "qty")  # type: ignore[arg-type]
    supplier = Supplier.objects.filter(pk=supplier_id).first() if supplier_id else None
    if supplier is None:
        raise ValidationFailed(errors={"supplier": [gettext_noop("Choose a supplier.")]})
    taken = take_fifo(ctx.stock, n, supplier_id=supplier.pk)
    amount = (
        sum((t.qty * t.unit_cost for t in taken), Decimal("0.00"))
        if credit_amount is None
        else credit_amount
    )
    credit = SupplierCredit.objects.create(
        supplier=supplier,
        amount=check_credit(amount),
        note=ctx.note,
        created_by=None if ctx.who is SYSTEM else ctx.who,
    )
    return _book_out(ctx, taken, MovementKind.SUPPLIER_RETURN, "supplier", credit.pk)


def adjust_stock(
    *,
    actor: Actor | None,
    variant_id: int,
    mode: Mode,
    expected_on_hand: int,
    note: str,
    qty: int | None = None,
    counted: int | None = None,
    reason: str = "",
    unit_cost: Decimal | None = None,
    supplier_id: int | None = None,
    credit_amount: Decimal | None = None,
    batch: UUID | None = None,
) -> UUID:
    """Change the stock of one variant and return the batch id. Owner only; the note is always
    required; `expected_on_hand` that differs from the locked value is a StaleEditError. `batch`
    is a one-time id made per form render: when its movements already exist the call raises
    AlreadySavedError (a replay never writes twice, even if on_hand is back at the old value)."""
    require_owner(actor, _WHAT)
    text = clean_note(note)
    if mode not in MODES:
        raise ValidationFailed(errors={"mode": [gettext_noop("Choose what to do.")]})
    with transaction.atomic():
        stock = lock_stock([variant_id])[variant_id]
        who = fresh_actor(actor, owner_only=True, what=_WHAT)
        refuse_replay(batch)
        if stock.on_hand != expected_on_hand:
            raise StaleEditError(gettext_noop("The stock changed since you opened this."))
        before, batch = stock.on_hand, batch or uuid4()
        ctx = _Ctx(stock, who, batch, text)
        if mode == "count":
            out = _do_count(ctx, counted, unit_cost)
        elif mode == "add":
            out = _do_add(ctx, qty, unit_cost, "add")
        elif mode == "remove":
            out = _do_remove(ctx, qty, reason)
        else:
            out = _do_supplier(ctx, qty, supplier_id, credit_amount)
        stock.refresh_from_db()
        log(
            who,
            "stock.adjusted",
            object_type="stock.variant",
            object_id=variant_id,
            data={
                "sku": Variant.objects.values_list("sku", flat=True).get(pk=variant_id),
                "mode": mode,
                "reason": out.reason,
                "delta": stock.on_hand - before,
                "on_hand": [before, stock.on_hand],
                "batch": str(batch),
                "lots": [{"lot_id": lot_id, "qty": q} for lot_id, q in out.lots],
                "credit_id": out.credit_id,
            },
        )
    return batch
