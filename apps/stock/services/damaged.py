"""Damaged stock (F9), owner only: mark damaged, write off, repair, send back to the supplier.

Same shape as adjustments: `lock_stock` first, owner re-read after the lock, a stale-value check
(`expected_on_hand` / `expected_qty_left`), one movement per effect with a shared batch, one
ActivityLog row. Lock order: VariantStock, then the origin StockLot, then the DamagedLot.
"""

from decimal import Decimal
from typing import NamedTuple
from uuid import UUID, uuid4

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.catalogue.models import Variant

from ..errors import StaleEditError, ValidationFailed
from ..models import (
    DamagedLot,
    DamagedSource,
    MovementKind,
    StockLot,
    Supplier,
    SupplierCredit,
    VariantStock,
)
from ._common import SYSTEM, Actor, check_credit, check_qty, fresh_actor, log, require_owner
from .adjustments import clean_note, refuse_replay
from .fifo import put_back, take_fifo
from .locks import lock_stock
from .movements import record

_WHAT = "Managing damaged stock"


def _sku(variant_id: int) -> str:
    return Variant.objects.values_list("sku", flat=True).get(pk=variant_id)


def _shift_damaged(variant_id: int, delta: int) -> None:
    """Move the `damaged` counter of a variant whose VariantStock row this transaction holds."""
    VariantStock.objects.filter(pk=variant_id).update(
        damaged=F("damaged") + delta, updated_at=timezone.now()
    )


def mark_damaged(
    *,
    actor: Actor | None,
    variant_id: int,
    qty: int,
    expected_on_hand: int,
    note: str,
    batch: UUID | None = None,
) -> list[DamagedLot]:
    """Move `qty` free units (oldest lots first) into damaged lots that keep the origin lot's
    cost: on_hand goes down, damaged goes up. One DamagedLot per origin lot. A one-time `batch`
    whose movements exist raises AlreadySavedError (a replayed POST writes nothing)."""
    require_owner(actor, _WHAT)
    text = clean_note(note)
    check_qty(qty)
    with transaction.atomic():
        stock = lock_stock([variant_id])[variant_id]
        who = fresh_actor(actor, owner_only=True, what=_WHAT)
        refuse_replay(batch)
        if stock.on_hand != expected_on_hand:
            raise StaleEditError(gettext_noop("The stock changed since you opened this."))
        batch, made = batch or uuid4(), []
        for t in take_fifo(stock, qty):
            dlot = DamagedLot.objects.create(
                variant_id=variant_id,
                lot_id=t.lot_id,
                source=DamagedSource.STOCK,
                qty_in=t.qty,
                qty_left=t.qty,
                unit_cost=t.unit_cost,
                cost_includes_vat=t.cost_includes_vat,
                note=text,
                created_by=None if who is SYSTEM else who,
            )
            record(
                kind=MovementKind.DAMAGED_IN,
                variant_id=variant_id,
                on_hand_delta=-t.qty,
                damaged_delta=t.qty,
                batch=batch,
                user=who,
                lot_id=t.lot_id,
                damaged_lot_id=dlot.pk,
                note=text,
            )
            made.append(dlot)
        _shift_damaged(variant_id, qty)
        log(
            who,
            "stock.damaged_marked",
            object_type="stock.variant",
            object_id=variant_id,
            data={
                "sku": _sku(variant_id),
                "qty": qty,
                "damaged_lot_ids": [d.pk for d in made],
                "batch": str(batch),
            },
        )
    return made


class _Opened(NamedTuple):
    stock: VariantStock
    who: Actor
    dlot: DamagedLot
    note: str


def _open(damaged_lot_id: int, actor: Actor | None, qty: int, expected: int, note: str) -> _Opened:
    """Shared start of the three damaged-lot actions: VariantStock, origin StockLot and
    DamagedLot locked in that order, owner re-read, stale and bound checks done.
    Raises DamagedLot.DoesNotExist for an unknown id (the portal answers 404)."""
    text = clean_note(note)
    check_qty(qty)
    variant_id, lot_id = DamagedLot.objects.values_list("variant_id", "lot_id").get(
        pk=damaged_lot_id
    )  # both are immutable (DB trigger), so reading them before the locks is safe
    stock = lock_stock([variant_id])[variant_id]
    who = fresh_actor(actor, owner_only=True, what=_WHAT)
    StockLot.objects.select_for_update(of=("self",)).get(pk=lot_id)
    dlot = DamagedLot.objects.select_for_update(of=("self",)).get(pk=damaged_lot_id)
    if dlot.qty_left != expected:
        raise StaleEditError(gettext_noop("The damaged stock changed since you opened this."))
    if qty > dlot.qty_left:
        raise ValidationFailed(
            errors={"qty": [gettext_noop("More units than are left in this damaged lot.")]}
        )
    return _Opened(stock, who, dlot, text)


def _take_out(dlot: DamagedLot, qty: int) -> None:
    DamagedLot.objects.filter(pk=dlot.pk).update(qty_left=F("qty_left") - qty)


def write_off(
    damaged_lot_id: int, *, actor: Actor | None, qty: int, expected_qty_left: int, note: str
) -> UUID:
    """Book `qty` damaged units as a loss (D5): damaged goes down, nothing else moves. The loss
    (qty x unit cost) goes to the ActivityLog."""
    require_owner(actor, _WHAT)
    with transaction.atomic():
        _, who, dlot, text = _open(damaged_lot_id, actor, qty, expected_qty_left, note)
        batch = uuid4()
        _take_out(dlot, qty)
        _shift_damaged(dlot.variant_id, -qty)
        record(
            kind=MovementKind.WRITE_OFF,
            variant_id=dlot.variant_id,
            on_hand_delta=0,
            damaged_delta=-qty,
            batch=batch,
            user=who,
            damaged_lot_id=dlot.pk,
            note=text,
        )
        log(
            who,
            "stock.written_off",
            object_type="stock.variant",
            object_id=dlot.variant_id,
            data={
                "sku": _sku(dlot.variant_id),
                "qty": qty,
                "damaged_lot_ids": [dlot.pk],
                "batch": str(batch),
                "loss": str(qty * dlot.unit_cost),
            },
        )
    return batch


def repair(
    damaged_lot_id: int, *, actor: Actor | None, qty: int, expected_qty_left: int, note: str
) -> UUID:
    """Put `qty` repaired units back into their origin lot (same cost, same FIFO age)."""
    require_owner(actor, _WHAT)
    with transaction.atomic():
        stock, who, dlot, text = _open(damaged_lot_id, actor, qty, expected_qty_left, note)
        batch = uuid4()
        put_back(stock, dlot.lot_id, qty)
        _take_out(dlot, qty)
        _shift_damaged(dlot.variant_id, -qty)
        record(
            kind=MovementKind.REPAIR_IN,
            variant_id=dlot.variant_id,
            on_hand_delta=qty,
            damaged_delta=-qty,
            batch=batch,
            user=who,
            lot_id=dlot.lot_id,
            damaged_lot_id=dlot.pk,
            note=text,
        )
        log(
            who,
            "stock.repaired",
            object_type="stock.variant",
            object_id=dlot.variant_id,
            data={
                "sku": _sku(dlot.variant_id),
                "qty": qty,
                "damaged_lot_ids": [dlot.pk],
                "batch": str(batch),
            },
        )
    return batch


def damaged_to_supplier(
    damaged_lot_id: int,
    *,
    actor: Actor | None,
    qty: int,
    expected_qty_left: int,
    supplier_id: int,
    credit_amount: Decimal | None,
    note: str,
) -> SupplierCredit:
    """Send damaged units back to a supplier with a credit (a note of what they owe, D0006).
    A missing `credit_amount` defaults to qty x unit cost."""
    require_owner(actor, _WHAT)
    with transaction.atomic():
        _, who, dlot, text = _open(damaged_lot_id, actor, qty, expected_qty_left, note)
        supplier = Supplier.objects.filter(pk=supplier_id).first() if supplier_id else None
        if supplier is None:
            raise ValidationFailed(errors={"supplier": [gettext_noop("Choose a supplier.")]})
        amount = qty * dlot.unit_cost if credit_amount is None else credit_amount
        credit = SupplierCredit.objects.create(
            supplier=supplier,
            amount=check_credit(amount),
            note=text,
            created_by=None if who is SYSTEM else who,
        )
        batch = uuid4()
        _take_out(dlot, qty)
        _shift_damaged(dlot.variant_id, -qty)
        record(
            kind=MovementKind.SUPPLIER_RETURN,
            variant_id=dlot.variant_id,
            on_hand_delta=0,
            damaged_delta=-qty,
            batch=batch,
            user=who,
            damaged_lot_id=dlot.pk,
            supplier_credit_id=credit.pk,
            reason="supplier",
            note=text,
        )
        log(
            who,
            "stock.damaged_to_supplier",
            object_type="stock.variant",
            object_id=dlot.variant_id,
            data={
                "sku": _sku(dlot.variant_id),
                "qty": qty,
                "damaged_lot_ids": [dlot.pk],
                "batch": str(batch),
                "credit_id": credit.pk,
            },
        )
    return credit
