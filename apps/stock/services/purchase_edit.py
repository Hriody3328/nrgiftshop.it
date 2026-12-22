"""Edit a purchase in place (Approach 6, H4). Order: Purchase row -> actor and window re-check ->
stale check -> lock_stock(old + new variants) -> live lines and lots -> plan -> write.

The whole change is planned before the first write, so a refused edit leaves nothing behind.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import F, Max
from django.utils import timezone
from django.utils.translation import gettext_noop

from ..errors import LockedError, Msg, NothingChangedError, StaleEditError, ValidationFailed
from ..models import MovementKind, Purchase, PurchaseLine, StockLot
from ..selectors.supplier_payments import has_live_payment, has_live_return
from ._common import (
    Actor,
    check_credit,
    check_qty,
    check_unit_cost,
    fresh_actor,
    log,
    require_actor,
)
from .credit import release_excess
from .movements import record
from .pay_state import refresh_pay_state
from .purchases import (
    LineInput,
    PurchaseState,
    add_lot,
    adjust_on_hand,
    check_available,
    check_date,
    check_may_change,
    check_not_confirmed,
    check_supplier,
    clean_text,
    lock_state,
    void_line,
)

_INCOMPLETE = gettext_noop("The form is incomplete. Reload the page and try again.")
SUPPLIER_LOCKED = gettext_noop(
    "The supplier cannot be changed while this purchase has payments. "
    "Void its payments first, or add a new purchase."
)
RETURN_LOCKED = gettext_noop(
    "The supplier cannot be changed: goods of this purchase were returned to the supplier."
)


class _Unchanged:
    """`bill_total=UNCHANGED`: the caller does not edit the bill total."""

    def __repr__(self) -> str:
        return "UNCHANGED"


UNCHANGED = _Unchanged()


@dataclass(frozen=True)
class LineEdit:
    line_id: int | None  # None = a new line
    variant_id: int
    qty: int
    unit_cost: Decimal
    remove: bool = False


@dataclass
class _Plan:
    header: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    note_changed: bool = False
    ref_changed: bool = False
    qty: list[tuple[PurchaseLine, StockLot, int]] = field(default_factory=list)
    cost: list[tuple[PurchaseLine, StockLot, Decimal]] = field(default_factory=list)
    removed: list[tuple[PurchaseLine, StockLot]] = field(default_factory=list)
    added: list[LineEdit] = field(default_factory=list)
    decreases: dict[int, int] = field(default_factory=dict)

    def empty(self) -> bool:
        return not (
            self.header
            or self.note_changed
            or self.ref_changed
            or self.qty
            or self.cost
            or self.removed
            or self.added
        )

    def bridge(self) -> dict[int, int]:
        """Per variant removed and added again in this edit: the units that are added."""
        gone = {lot.variant_id for _, lot in self.removed}
        out: dict[int, int] = {}
        for edit in self.added:
            if edit.variant_id in gone:
                out[edit.variant_id] = out.get(edit.variant_id, 0) + edit.qty
        return out

    def net_decreases(self) -> dict[int, int]:
        """Units that really leave per variant: removals and cuts minus units added in the same
        edit (removing a line and adding the product again nets out)."""
        added: dict[int, int] = {}
        for edit in self.added:
            added[edit.variant_id] = added.get(edit.variant_id, 0) + edit.qty
        net = {v: q - added.get(v, 0) for v, q in self.decreases.items()}
        return {v: q for v, q in net.items() if q > 0}

    def lower(self, variant_id: int, qty: int) -> None:
        self.decreases[variant_id] = self.decreases.get(variant_id, 0) + qty


# ---- input shape --------------------------------------------------------------------------------


def _check_shape(lines: Sequence[LineEdit]) -> None:
    """Bounds on every line that stays or is added (removed lines carry no usable values)."""
    maximum = int(settings.STOCK_PURCHASE_MAX_LINES)
    if len(lines) > 2 * maximum:  # live lines <= maximum, plus the removed ones
        raise ValidationFailed(errors={"lines": [_INCOMPLETE]})
    for i, line in enumerate(lines):
        if line.line_id is not None and (
            isinstance(line.line_id, bool) or not isinstance(line.line_id, int)
        ):
            raise TypeError("line_id must be an int or None")
        if line.remove:
            continue
        problems: dict[str, list[str]] = {}
        for name, check in (("qty", check_qty), ("unit_cost", check_unit_cost)):
            try:
                check(getattr(line, name), name)
            except ValidationFailed as exc:
                problems.update({f"lines.{i}.{k}": v for k, v in exc.errors.items()})
        if problems:
            raise ValidationFailed(errors=problems)


# ---- planning -----------------------------------------------------------------------------------


def _plan_existing(
    state: PurchaseState, lines: Sequence[LineEdit], plan: _Plan
) -> tuple[dict[str, list[str]], list[int]]:
    """Plan qty / cost / removal of the posted existing lines. Returns (errors, kept variants)."""
    existing = {ln.pk: (ln, lot) for ln, lot in state.rows}
    errors: dict[str, list[str]] = {}
    kept: list[int] = []
    for i, edit in enumerate(lines):
        if edit.line_id is None:
            continue
        line, lot = existing[edit.line_id]
        if edit.variant_id != line.variant_id:
            errors[f"lines.{i}.variant"] = [gettext_noop("A line's product cannot be changed.")]
            kept.append(line.variant_id)
        elif edit.remove:
            if state.is_touched(lot):
                raise LockedError(gettext_noop("Stock from a line was already used: it stays."))
            plan.removed.append((line, lot))
            plan.lower(lot.variant_id, lot.qty_left)
        else:
            kept.append(line.variant_id)
            _plan_values(line, lot, edit, plan, errors, f"lines.{i}")
    return errors, kept


def _plan_values(
    line: PurchaseLine,
    lot: StockLot,
    edit: LineEdit,
    plan: _Plan,
    errors: dict[str, list[str]],
    key: str,
) -> None:
    if edit.qty != line.qty:
        used = lot.qty_in - lot.qty_left
        if edit.qty < used:
            errors[f"{key}.qty"] = [
                Msg(gettext_noop("%(n)d are already used: the quantity cannot be lower."), n=used)
            ]
        else:
            plan.qty.append((line, lot, edit.qty))
            if edit.qty < line.qty:
                plan.lower(lot.variant_id, line.qty - edit.qty)
    if edit.unit_cost != line.unit_cost:
        plan.cost.append((line, lot, edit.unit_cost))


def _plan_added(
    lines: Sequence[LineEdit], kept: list[int], plan: _Plan, errors: dict[str, list[str]]
) -> None:
    seen = set(kept)
    for i, edit in enumerate(lines):
        if edit.line_id is not None or edit.remove:
            continue
        if edit.variant_id in seen:
            errors[f"lines.{i}.variant"] = [gettext_noop("This product is already in the list.")]
        seen.add(edit.variant_id)
        plan.added.append(edit)
    if not seen:
        raise ValidationFailed(errors={"lines": [gettext_noop("No lines left: use Void instead.")]})
    if len(seen) > int(settings.STOCK_PURCHASE_MAX_LINES):
        errors["lines"] = [gettext_noop("Too many products in this purchase.")]


def _plan_header(
    purchase: Purchase,
    state: PurchaseState,
    plan: _Plan,
    *,
    supplier_id: int | None,
    date: date_type,
    invoice_ref: str,
    note: str,
    bill_total: Decimal | _Unchanged | None = UNCHANGED,
) -> None:
    if not isinstance(bill_total, _Unchanged) and bill_total != purchase.bill_total:
        if bill_total is not None:
            check_credit(bill_total, "bill_total")
        elif not purchase.rates_include_vat:  # rates without IVA: the lines are not what is paid
            raise ValidationFailed(
                errors={
                    "bill_total": [
                        gettext_noop("Type the bill total: the rates of this purchase exclude IVA.")
                    ]
                }
            )
        old = purchase.bill_total
        plan.header["bill_total"] = (
            None if old is None else str(old),
            None if bill_total is None else str(bill_total),
        )
    if supplier_id != purchase.supplier_id:
        check_supplier(supplier_id, keep=purchase.supplier_id)
        # plan-020 (Review 3): a purchase with ANY live payment keeps its supplier, so credit
        # and payments cannot land on the wrong one. Only "no supplier -> a supplier" is free.
        if purchase.supplier_id is not None and has_live_payment(purchase.pk):
            raise ValidationFailed(errors={"supplier": [SUPPLIER_LOCKED]})
        # plan-021: a live purchase return holds credit with this supplier (a DB trigger backs it)
        if purchase.supplier_id is not None and has_live_return(purchase.pk):
            raise ValidationFailed(errors={"supplier": [RETURN_LOCKED]})
        plan.header["supplier_id"] = (purchase.supplier_id, supplier_id)
    if date != purchase.date:
        check_date(date)
        if state.touched:
            raise LockedError(gettext_noop("The date cannot change: some stock was already used."))
        plan.header["date"] = (purchase.date.isoformat(), date.isoformat())
    if invoice_ref != purchase.invoice_ref:
        plan.ref_changed = True  # the invoice number is free text: the log keeps the field only
    plan.note_changed = note != purchase.note


def _make_plan(
    purchase: Purchase,
    state: PurchaseState,
    lines: Sequence[LineEdit],
    **header: Any,
) -> _Plan:
    ids = [ln.line_id for ln in lines if ln.line_id is not None]
    if len(set(ids)) != len(ids) or set(ids) != {ln.pk for ln, _ in state.rows}:
        raise ValidationFailed(errors={"lines": [_INCOMPLETE]})  # foreign, voided or missing id
    plan = _Plan()
    errors, kept = _plan_existing(state, lines, plan)
    _plan_added(lines, kept, plan, errors)
    if errors:
        raise ValidationFailed(errors=errors)
    _plan_header(purchase, state, plan, **header)
    return plan


# ---- writing ------------------------------------------------------------------------------------


def _apply_lines(purchase: Purchase, state: PurchaseState, plan: _Plan, who: Actor) -> None:
    now, batch = timezone.now(), uuid4()
    # A product removed and added again in one edit: its units in the new line must be counted
    # before the old line leaves, or the counter dips below `reserved` (immediate CHECK) for a
    # moment. A temporary bridge covers the gap; it is taken back after the new lot is booked.
    bridge = plan.bridge()
    for variant_id, qty in bridge.items():
        adjust_on_hand(variant_id, qty)
    for line, lot in plan.removed:
        void_line(line, lot, batch=batch, who=who, now=now)
    position = (
        PurchaseLine.objects.filter(purchase_id=purchase.pk).aggregate(m=Max("position"))["m"]
        if plan.added
        else None
    )
    position = -1 if position is None else position
    for edit in plan.added:
        position += 1
        line = PurchaseLine.objects.create(
            purchase=purchase,
            variant_id=edit.variant_id,
            position=position,
            qty=edit.qty,
            unit_cost=edit.unit_cost,
        )
        item = LineInput(edit.variant_id, edit.qty, edit.unit_cost)
        add_lot(purchase, line, item, who=who, batch=batch)
    for variant_id, qty in bridge.items():
        adjust_on_hand(variant_id, -qty)
    for line, lot, qty in plan.qty:
        delta = qty - line.qty
        PurchaseLine.objects.filter(pk=line.pk).update(qty=qty)
        StockLot.objects.filter(pk=lot.pk).update(
            qty_in=F("qty_in") + delta, qty_left=F("qty_left") + delta
        )
        adjust_on_hand(lot.variant_id, delta)
        record(
            kind=MovementKind.PURCHASE_FIX,
            variant_id=lot.variant_id,
            on_hand_delta=delta,
            damaged_delta=0,
            batch=batch,
            user=who,
            lot_id=lot.pk,
            purchase_line_id=line.pk,
        )
    for line, lot, cost in plan.cost:
        PurchaseLine.objects.filter(pk=line.pk).update(unit_cost=cost)
        StockLot.objects.filter(pk=lot.pk).update(unit_cost=cost)
    if "date" in plan.header:
        gone = {ln.pk for ln, _ in plan.removed}
        live = [lot.pk for ln, lot in state.rows if ln.pk not in gone]
        StockLot.objects.filter(pk__in=live).update(received_on=purchase.date)


def _check_line_cap(purchase: Purchase, plan: _Plan) -> None:
    """Lines are soft-removed, so the rows of one purchase only grow: cap them, voided included."""
    if not plan.added:
        return
    cap = 3 * int(settings.STOCK_PURCHASE_MAX_LINES)
    if PurchaseLine.objects.filter(purchase_id=purchase.pk).count() + len(plan.added) > cap:
        raise ValidationFailed(
            errors={
                "lines": [gettext_noop("This purchase has too many lines. Start a new purchase.")]
            }
        )


def _log_data(plan: _Plan) -> dict[str, Any]:
    """Old -> new for ids, dates, rates, quantities; free text (invoice no., note) is not logged."""
    changed: dict[str, dict[str, list[Any]]] = {}
    for line, _, qty in plan.qty:
        changed.setdefault(str(line.pk), {})["qty"] = [line.qty, qty]
    for line, _, cost in plan.cost:
        changed.setdefault(str(line.pk), {})["unit_cost"] = [str(line.unit_cost), str(cost)]
    return {
        "changes": {k: list(v) for k, v in plan.header.items()},
        "text_fields": [
            name
            for name, changed in (("invoice_ref", plan.ref_changed), ("note", plan.note_changed))
            if changed
        ],
        "lines": {
            "added": [
                {"variant_id": a.variant_id, "qty": a.qty, "unit_cost": str(a.unit_cost)}
                for a in plan.added
            ],
            "removed": [ln.pk for ln, _ in plan.removed],
            "changed": changed,
        },
    }


def update_purchase(
    purchase_id: int,
    *,
    actor: Actor | None,
    loaded_at: datetime,
    supplier_id: int | None,
    date: date_type,
    invoice_ref: str,
    note: str,
    lines: Sequence[LineEdit],
    bill_total: Decimal | _Unchanged | None = UNCHANGED,
) -> Purchase:
    """Correct a purchase. Every live line must be posted (with its `line_id`); new lines have
    `line_id=None`; `remove=True` drops a line (only while unused). Raises PermissionDeniedError
    (not yours), LockedError (window closed, voided, stock used), StaleEditError,
    ShortStockError (units reserved), ValidationFailed, NothingChangedError (no write)."""
    require_actor(actor)
    ref, text = clean_text(invoice_ref, note)
    _check_shape(lines)
    with transaction.atomic():
        purchase = Purchase.objects.select_for_update(of=("self",)).get(pk=purchase_id)
        who = fresh_actor(actor)
        check_may_change(purchase, who)
        check_not_confirmed(purchase)
        if purchase.updated_at != loaded_at:
            raise StaleEditError(gettext_noop("This purchase was changed by someone else."))
        new_variants = [e.variant_id for e in lines if e.line_id is None and not e.remove]
        state = lock_state(purchase.pk, new_variants)
        plan = _make_plan(
            purchase,
            state,
            lines,
            supplier_id=supplier_id,
            date=date,
            invoice_ref=ref,
            note=text,
            bill_total=bill_total,
        )
        if plan.empty():
            raise NothingChangedError(gettext_noop("Nothing changed."))
        _check_line_cap(purchase, plan)
        check_available(state.stocks, plan.net_decreases())
        data = _log_data(plan)
        purchase.supplier_id, purchase.date = supplier_id, date
        purchase.invoice_ref, purchase.note = ref, text
        if "bill_total" in plan.header:
            purchase.bill_total = bill_total  # type: ignore[assignment]
        _apply_lines(purchase, state, plan, who)
        purchase.save(
            update_fields=["supplier", "date", "invoice_ref", "note", "bill_total", "updated_at"]
        )
        # plan-020: a payable that fell below what was paid returns the extra to supplier credit
        # (allocations trimmed first, then single payments converted). Raising it places nothing.
        released = release_excess(purchase, who=who)
        refresh_pay_state(purchase)  # plan-018: new lines, rates or bill total move the due
        if released.total:
            data["credit"] = {
                "trimmed": str(released.trimmed),
                "converted": str(released.converted),
            }
        log(
            who,
            "stock.purchase_updated",
            object_type="stock.purchase",
            object_id=purchase.pk,
            data=data,
        )
    return purchase
