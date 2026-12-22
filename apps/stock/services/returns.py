"""Purchase returns: goods back to the supplier, as supplier credit (plan-021).

A return takes units out of CHOSEN purchase lots (not FIFO: the owner picks the lot, so the rate is
the one he bought at) and makes one supplier-credit header (`SupplierPayment`, origin "return",
type "return_credit", amount = the credit total). The credit waits for the supplier's next
purchase (`place_credit`); nothing is placed here. A return is never edited: it is voided and
entered again.

Lock order (plan-020, extended): Supplier (FOR NO KEY UPDATE) -> Purchase rows of the chosen lots,
id ascending, in ONE query (a concurrent edit or void of the purchase cannot move the lot) ->
`lock_stock` -> the lots -> payment rows. `void_return` takes the same order and adds the return
row and its header right after the Supplier. Owner only (D3: lots show purchase rates). No amounts
in error messages (S2); the activity log never keeps the credit note number or the note.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal
from uuid import UUID, uuid4, uuid5

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from ..errors import (
    DuplicateEntryError,
    LockedError,
    Msg,
    StaleEditError,
    ValidationFailed,
)
from ..models import (
    MovementKind,
    Purchase,
    PurchasePayment,
    PurchaseReturn,
    PurchaseReturnLine,
    StockLot,
    SupplierPayment,
    SupplierPayMethod,
    SupplierPayOrigin,
)
from ..selectors.supplier_payments import supplier_credit_with_cost
from ._common import (
    SYSTEM,
    Actor,
    check_qty,
    check_unit_cost,
    fresh_actor,
    log,
    require_actor,
    require_owner,
)
from .credit import lock_supplier
from .fifo import put_back, take_from_lot
from .locks import lock_stock
from .movements import record
from .pay_state import check_payment_amount, refresh_pay_states
from .purchases import author_id, check_available, check_date, clean_reason, clean_text
from .supplier_payments import Reopened

_ZERO = Decimal("0.00")
_OWNER_ONLY = gettext_noop("A purchase return")
_BAD_LOT = gettext_noop("Choose stock of this supplier.")
_NEED_TOTAL = gettext_noop("Type the credit total: the rates of this purchase exclude IVA.")
_REFUND_NEEDS = gettext_noop("Void the refund first.")
# an allocation reason shows on the purchase page, which staff see: no money, no names (D3)
_ALLOC_VOID_REASON = gettext_noop("Return voided")


@dataclass(frozen=True)
class ReturnLineInput:
    """One posted line: the lot, the quantity, and the rate the page showed (`rate_seen`)."""

    lot_id: int
    qty: int
    rate_seen: Decimal


@dataclass(frozen=True)
class VoidReturnResult:
    ret: PurchaseReturn
    voided: bool  # False: it was already voided (nothing changed)
    reopened: tuple[Reopened, ...]  # purchases that owe money again


def credit_key(entry_key: UUID) -> UUID:
    """The key of the credit header a return writes."""
    return uuid5(entry_key, "credit")


def _replay(entry_key: UUID, actor: Actor, supplier_id: int) -> PurchaseReturn | None:
    """S5: a key is found only among the caller's own returns to this supplier; another user's
    key, or the caller's key used for another supplier, is a 409 that reveals nothing."""
    row = PurchaseReturn.objects.filter(entry_key=entry_key).first()
    if row is None:
        return None
    if row.created_by_id != author_id(actor) or row.supplier_id != supplier_id:
        raise DuplicateEntryError(gettext_noop("This entry was already used."))
    return row


def _clean_text(credit_ref: str, note: str) -> tuple[str, str]:
    try:
        return clean_text(credit_ref, note)
    except ValidationFailed as exc:  # the rule of a purchase's invoice number, at its own field
        errors = {("credit_ref" if k == "invoice_ref" else k): v for k, v in exc.errors.items()}
        raise ValidationFailed(errors=errors) from exc


def _clean_lines(lines: Sequence[ReturnLineInput]) -> list[ReturnLineInput]:
    maximum = int(settings.STOCK_PURCHASE_MAX_LINES)
    if not 1 <= len(lines) <= maximum:
        raise ValidationFailed(
            errors={"lines": [Msg(gettext_noop("Add from 1 to %(n)d products."), n=maximum)]}
        )
    seen: set[int] = set()
    for i, line in enumerate(lines):
        problems: dict[str, list[str]] = {}
        for check, value, field in (
            (check_qty, line.qty, "qty"),
            (check_unit_cost, line.rate_seen, "rate_seen"),
        ):
            try:
                check(value, field)  # type: ignore[arg-type]
            except ValidationFailed as exc:
                problems.update({f"lines.{i}.{k}": v for k, v in exc.errors.items()})
        if line.lot_id in seen:
            problems[f"lines.{i}.lot"] = [gettext_noop("This stock is already in the list.")]
        seen.add(line.lot_id)
        if problems:
            raise ValidationFailed(errors=problems)
    return list(lines)


def receive_return(
    *,
    actor: Actor | None,
    entry_key: UUID,
    supplier_id: int,
    date: date_type,
    credit_ref: str = "",
    note: str = "",
    lines: Sequence[ReturnLineInput],
    credit_total: Decimal | None = None,
) -> tuple[PurchaseReturn, bool]:
    """Take units back out of chosen purchase lots and make supplier credit: (return, created).

    The same `entry_key` from the same user for the same supplier returns the first return with
    created=False; another user's key or another supplier raises DuplicateEntryError. The credit
    total is typed (required when a lot's rates exclude IVA) or defaults to the sum of qty x rate.

    Raises PermissionDeniedError (not the owner), ValidationFailed (bad input; "Choose stock of
    this supplier." at `lines` for a lot of another supplier, a voided purchase, an adjustment
    lot, a missing lot; `lines.<i>.qty` above what the lot holds; `credit_total`; `date` before a
    purchase date), StaleEditError (a lot's rate is no longer `rate_seen`), ShortStockError
    (reserved units, summed per product), DuplicateEntryError. Supplier.DoesNotExist for a bad
    supplier id. No credit is placed on any purchase."""
    require_actor(actor)
    require_owner(actor, _OWNER_ONLY)
    if not isinstance(entry_key, UUID):
        raise TypeError("entry_key must be a UUID")
    if (found := _replay(entry_key, actor, supplier_id)) is not None:  # type: ignore[arg-type]
        return found, False
    check_date(date)
    ref, text = _clean_text(credit_ref, note)
    clean = _clean_lines(lines)
    typed = None if credit_total is None else check_payment_amount(credit_total, "credit_total")
    wanted = {line.lot_id: line for line in clean}
    with transaction.atomic():
        lock_supplier(supplier_id)  # 1. the Supplier row, no_key
        who = fresh_actor(actor, owner_only=True, what=_OWNER_ONLY)
        if (found := _replay(entry_key, who, supplier_id)) is not None:
            return found, False
        # 2. the purchases of the chosen lots, ONE query, id ascending (no lock needed to find
        # them: a lot never moves to another purchase)
        owners = dict(
            StockLot.objects.filter(pk__in=wanted, purchase_line__isnull=False).values_list(
                "pk", "purchase_line__purchase_id"
            )
        )
        if len(owners) != len(wanted):
            raise ValidationFailed(errors={"lines": [_BAD_LOT]})
        purchases = {
            p.pk: p
            for p in Purchase.objects.select_for_update(of=("self",))
            .filter(pk__in=set(owners.values()))
            .order_by("pk")
        }
        if len(purchases) != len(set(owners.values())) or any(
            p.supplier_id != supplier_id or p.voided_at is not None for p in purchases.values()
        ):
            raise ValidationFailed(errors={"lines": [_BAD_LOT]})
        # 3. stock rows of the variants, then 4. the lots (variant, received_on, id)
        variant_ids = set(
            StockLot.objects.filter(pk__in=wanted).values_list("variant_id", flat=True)
        )
        stocks = lock_stock(variant_ids)
        lots = {
            lot.pk: lot
            for lot in StockLot.objects.select_for_update(of=("self",))
            .filter(pk__in=wanted)
            .order_by("variant_id", "received_on", "id")
        }
        sums: dict[int, int] = {}
        for i, item in enumerate(clean):
            lot = lots[item.lot_id]
            if lot.voided_at is not None or purchases[owners[lot.pk]].voided_at is not None:
                raise ValidationFailed(errors={"lines": [_BAD_LOT]})
            if lot.unit_cost != item.rate_seen:
                raise StaleEditError(gettext_noop("The rates changed. Open the list again."))
            if item.qty > lot.qty_left:
                raise ValidationFailed(
                    errors={
                        f"lines.{i}.qty": [
                            Msg(gettext_noop("Only %(n)d left in this lot."), n=lot.qty_left)
                        ]
                    }
                )
            if date < purchases[owners[lot.pk]].date:
                raise ValidationFailed(
                    errors={"date": [gettext_noop("The date cannot be before the purchase.")]}
                )
            sums[lot.variant_id] = sums.get(lot.variant_id, 0) + item.qty
        check_available(stocks, sums)  # H3: free units = on_hand - reserved, per product
        lines_total = sum((item.qty * lots[item.lot_id].unit_cost for item in clean), _ZERO)
        if typed is None and any(not lots[item.lot_id].cost_includes_vat for item in clean):
            raise ValidationFailed(errors={"credit_total": [_NEED_TOTAL]})
        total = typed if typed is not None else check_payment_amount(lines_total, "credit_total")
        ret = _insert_return(
            who,
            entry_key,
            supplier_id=supplier_id,
            date=date,
            credit_ref=ref,
            note=text,
            credit_total=total,
        )
        if ret is None:  # lost the UNIQUE(entry_key) race
            found = _replay(entry_key, who, supplier_id)
            if found is None:
                raise RuntimeError("entry_key conflict without a row")
            return found, False
        SupplierPayment.objects.create(
            supplier_id=supplier_id,
            paid_on=date,
            method=SupplierPayMethod.RETURN_CREDIT,
            amount=total,
            reference=ret.number,
            origin=SupplierPayOrigin.RETURN,
            purchase_return=ret,
            entry_key=credit_key(entry_key),
            created_by=who,
        )
        batch = uuid4()
        for position, item in enumerate(clean):
            lot = lots[item.lot_id]
            line = PurchaseReturnLine.objects.create(
                purchase_return=ret,
                lot=lot,
                variant_id=lot.variant_id,
                qty=item.qty,
                unit_cost=lot.unit_cost,
                cost_includes_vat=lot.cost_includes_vat,
                position=position,
            )
            take_from_lot(stocks[lot.variant_id], lot, item.qty)
            record(
                kind=MovementKind.SUPPLIER_RETURN,
                variant_id=lot.variant_id,
                on_hand_delta=-item.qty,
                damaged_delta=0,
                batch=batch,
                user=who,
                lot_id=lot.pk,
                purchase_return_line_id=line.pk,
            )
        log(
            who,
            "stock.return_created",
            object_type="stock.purchase_return",
            object_id=ret.pk,
            data={
                "number": ret.number,
                "supplier_id": supplier_id,
                "date": date.isoformat(),
                "credit_total": str(total),
                "lines_total": str(lines_total),
                "qty": sum(item.qty for item in clean),
                "lines": [
                    {
                        "lot_id": item.lot_id,
                        "variant_id": lots[item.lot_id].variant_id,
                        "qty": item.qty,
                        "unit_cost": str(lots[item.lot_id].unit_cost),
                    }
                    for item in clean
                ],
            },
        )
    return ret, True


def _insert_return(who: Actor, entry_key: UUID, **fields: object) -> PurchaseReturn | None:
    """Savepoint insert: None when another request won the UNIQUE(entry_key) race."""
    try:
        with transaction.atomic():
            ret = PurchaseReturn.objects.create(
                entry_key=entry_key,
                created_by=None if who is SYSTEM else who,
                **fields,
            )
            ret.refresh_from_db(fields=["number"])  # the database wrote it (db_default)
            return ret
    except IntegrityError:
        if PurchaseReturn.objects.filter(entry_key=entry_key).exists():
            return None
        raise


def void_return(return_id: int, *, actor: Actor | None, reason: str) -> VoidReturnResult:
    """Void a return as a whole (owner, reason required): the units go back into their lots, the
    credit header and its live allocations are voided (those purchases owe money again: `reopened`
    lists them), and the pay states are recomputed. A return voided before gives voided=False.

    Raises PermissionDeniedError, ValidationFailed (reason), PurchaseReturn.DoesNotExist,
    LockedError ("Void the refund first.": a live refund needs the credit)."""
    require_actor(actor)
    require_owner(actor, _OWNER_ONLY)
    text = clean_reason(reason)
    with transaction.atomic():
        supplier_id = PurchaseReturn.objects.values_list("supplier_id", flat=True).get(pk=return_id)
        lock_supplier(supplier_id)  # 1. Supplier
        ret = PurchaseReturn.objects.select_for_update(no_key=True, of=("self",)).get(pk=return_id)
        header = SupplierPayment.objects.select_for_update(no_key=True, of=("self",)).get(
            purchase_return_id=return_id
        )
        who = fresh_actor(actor, owner_only=True, what=_OWNER_ONLY)
        if ret.voided_at is not None:
            return VoidReturnResult(ret, False, ())
        if supplier_credit_with_cost(supplier_id, excluding_header=header.pk) < 0:
            raise LockedError(_REFUND_NEEDS)
        lines = list(PurchaseReturnLine.objects.filter(purchase_return_id=return_id).order_by("id"))
        # 3. the purchases of its lots and of its live allocations: ids read once, locked in one
        # query ascending, the allocations re-selected FOR UPDATE under those locks (a trim may
        # have replaced a row in between)
        ids = set(
            StockLot.objects.filter(pk__in=[ln.lot_id for ln in lines]).values_list(
                "purchase_line__purchase_id", flat=True
            )
        ) | set(
            PurchasePayment.objects.filter(
                supplier_payment_id=header.pk, voided_at__isnull=True
            ).values_list("purchase_id", flat=True)
        )
        purchases = {
            p.pk: p
            for p in Purchase.objects.select_for_update(of=("self",))
            .filter(pk__in=ids)
            .order_by("pk")
        }
        # 4. stock rows, 5. the lots
        stocks = lock_stock({ln.variant_id for ln in lines})
        list(
            StockLot.objects.select_for_update(of=("self",))
            .filter(pk__in=[ln.lot_id for ln in lines])
            .order_by("variant_id", "received_on", "id")
        )
        # 6. the live allocations, void them
        live = list(
            PurchasePayment.objects.select_for_update(of=("self",))
            .filter(supplier_payment_id=header.pk, voided_at__isnull=True)
            .order_by("id")
        )
        now = timezone.now()
        if live:
            PurchasePayment.objects.filter(pk__in=[r.pk for r in live]).update(
                voided_at=now, voided_by=who, void_reason=_ALLOC_VOID_REASON
            )
        # 7. the units back, one return_void movement per line
        batch = uuid4()
        for ln in lines:
            put_back(stocks[ln.variant_id], ln.lot_id, ln.qty)
            record(
                kind=MovementKind.RETURN_VOID,
                variant_id=ln.variant_id,
                on_hand_delta=ln.qty,
                damaged_delta=0,
                batch=batch,
                user=who,
                lot_id=ln.lot_id,
                purchase_return_line_id=ln.pk,
            )
        SupplierPayment.objects.filter(pk=header.pk).update(
            voided_at=now, voided_by=who, void_reason=text
        )
        PurchaseReturn.objects.filter(pk=ret.pk).update(
            voided_at=now, voided_by=who, void_reason=text
        )
        ret.voided_at, ret.voided_by, ret.void_reason = now, who, text
        back: dict[int, Decimal] = {}
        for row in live:
            back[row.purchase_id] = back.get(row.purchase_id, _ZERO) + row.amount
        refresh_pay_states(sorted(back))  # 8. pay states
        reopened = tuple(
            Reopened(pid, purchases[pid].number, amount)
            for pid, amount in sorted(back.items())
            if pid in purchases and purchases[pid].voided_at is None
        )
        log(
            who,
            "stock.return_voided",
            object_type="stock.purchase_return",
            object_id=ret.pk,
            data={
                "number": ret.number,
                "supplier_id": supplier_id,
                "credit_total": str(ret.credit_total),
                "qty": sum(ln.qty for ln in lines),
                "purchase_ids": sorted(back),
            },
        )
    return VoidReturnResult(ret, True, reopened)
