"""Receive and void purchases (F3, F4). One lot and one `purchase_in` movement per line; every
counter change goes through `lock_stock` plus an F() update on the locked row."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.actors import is_owner
from apps.catalogue.models import Variant
from apps.shop.selectors import get_settings

from .. import rules
from ..errors import (
    DuplicateEntryError,
    LockedError,
    Msg,
    PermissionDeniedError,
    ShortStockError,
    StaleEditError,
    ValidationFailed,
)
from ..models import (
    LotSource,
    MovementKind,
    Purchase,
    PurchaseLine,
    StockLot,
    StockMovement,
    Supplier,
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
    require_actor,
)
from .locks import lock_stock
from .movements import record
from .pay_state import (
    PaymentInput,
    check_method,
    check_payable,
    check_payment_amount,
    clean_reference,
    insert_payment,
    refresh_pay_state,
    void_live_payments,
)

_BOOKING_KINDS = (MovementKind.PURCHASE_IN, MovementKind.PURCHASE_FIX)


@dataclass(frozen=True)
class LineInput:
    variant_id: int
    qty: int
    unit_cost: Decimal


# ---- shared helpers (also used by purchase_edit) ----------------------------------------------


def adjust_on_hand(variant_id: int, delta: int) -> None:
    """Move the on_hand counter of a variant whose row this transaction holds locked."""
    VariantStock.objects.filter(pk=variant_id).update(
        on_hand=F("on_hand") + delta, updated_at=timezone.now()
    )


def author_id(actor: Actor) -> int | None:
    return None if actor is SYSTEM else actor.pk  # type: ignore[union-attr]


def check_date(value: date_type) -> date_type:
    """Not in the future, not older than STOCK_PURCHASE_MAX_AGE_DAYS (Europe/Rome today)."""
    if isinstance(value, datetime) or not isinstance(value, date_type):
        raise TypeError("date must be a date")
    today = timezone.localdate()
    oldest = today - timedelta(days=int(settings.STOCK_PURCHASE_MAX_AGE_DAYS))
    if value > today:
        raise ValidationFailed(errors={"date": [gettext_noop("The date cannot be in the future.")]})
    if value < oldest:
        raise ValidationFailed(
            errors={"date": [gettext_noop("The date is too far in the past (365 days at most).")]}
        )
    return value


def clean_text(invoice_ref: str, note: str) -> tuple[str, str]:
    errors: dict[str, list[str]] = {}
    ref = (invoice_ref or "").strip()
    text = (note or "").strip()
    if len(ref) > 60 or "\n" in ref or "\r" in ref:
        errors["invoice_ref"] = [gettext_noop("Use at most 60 characters on one line.")]
    if len(text) > 500:
        errors["note"] = [gettext_noop("Use at most 500 characters.")]
    if errors:
        raise ValidationFailed(errors=errors)
    return ref, text


def check_supplier(supplier_id: int | None, *, keep: int | None = None) -> Supplier | None:
    """The supplier must exist and be active; `keep` is the current one on an edit (an inactive
    supplier is kept only when unchanged)."""
    if supplier_id is None:
        return None
    supplier = Supplier.objects.filter(pk=supplier_id).first()
    if supplier is None or (not supplier.active and supplier_id != keep):
        raise ValidationFailed(
            errors={"supplier": [gettext_noop("Choose an active supplier or leave it empty.")]}
        )
    return supplier


def check_may_change(purchase: Purchase, who: Actor) -> None:
    """S3, called under the Purchase lock with the re-read actor and the server clock."""
    if not rules.edit_window_open(purchase.created_by_id, purchase.created_at, who, timezone.now()):
        if author_id(who) != purchase.created_by_id:
            raise PermissionDeniedError(gettext_noop("You can only change your own purchases."))
        raise LockedError(gettext_noop("The 24-hour edit window has closed."))
    if purchase.voided_at is not None:
        raise LockedError(gettext_noop("This purchase was voided."))


def check_not_confirmed(purchase: Purchase) -> None:
    """plan-019: a confirmed purchase is never edited again, by anyone."""
    if purchase.confirmed_at is not None:
        raise LockedError(gettext_noop("This purchase is confirmed and can no longer be edited."))


def check_available(stocks: dict[int, VariantStock], decreases: dict[int, int]) -> None:
    """H3: units can leave only from the free part (on_hand - reserved)."""
    for variant_id, qty in sorted(decreases.items()):
        stock = stocks[variant_id]
        free = max(stock.on_hand - stock.reserved, 0)
        if qty > free:
            raise ShortStockError(
                Msg(gettext_noop("%(n)d units are reserved by open orders."), n=stock.reserved),
                variant_id=variant_id,
                available=free,
            )


@dataclass
class PurchaseState:
    """The locked state of a purchase: variant counters, each live line with its lot, and the
    lots that are used (units gone, or any movement besides the purchase's own)."""

    stocks: dict[int, VariantStock]
    rows: list[tuple[PurchaseLine, StockLot]]
    touched: set[int]

    def is_touched(self, lot: StockLot) -> bool:
        return lot.pk in self.touched


def lock_state(purchase_id: int, extra_variant_ids: Iterable[int] = ()) -> PurchaseState:
    """H4 order (the Purchase row is already locked): lock_stock(old + new variants), then the
    live lines, then their lots, then decide what is used. All with of=("self",), no joins."""
    old = set(
        PurchaseLine.objects.filter(purchase_id=purchase_id, voided_at__isnull=True).values_list(
            "variant_id", flat=True
        )
    )
    ids = old | set(extra_variant_ids)
    stocks = lock_stock(ids) if ids else {}
    lines = list(
        PurchaseLine.objects.select_for_update(of=("self",))
        .filter(purchase_id=purchase_id, voided_at__isnull=True)
        .order_by("id")
    )
    lots = {
        lot.purchase_line_id: lot
        for lot in StockLot.objects.select_for_update(of=("self",))
        .filter(purchase_line_id__in=[ln.pk for ln in lines])
        .order_by("variant_id", "received_on", "id")
    }
    rows = [(ln, lots[ln.pk]) for ln in lines]
    moved = set(
        StockMovement.objects.filter(lot_id__in=[lot.pk for lot in lots.values()])
        .exclude(kind__in=_BOOKING_KINDS)
        .values_list("lot_id", flat=True)
    )
    touched = {lot.pk for _, lot in rows if lot.qty_left != lot.qty_in or lot.pk in moved}
    return PurchaseState(stocks, rows, touched)


def void_line(line: PurchaseLine, lot: StockLot, *, batch: UUID, who: Actor, now: datetime) -> int:
    """Soft-remove an unused line: voided_at, qty_left 0, a purchase_fix movement. Returns qty."""
    qty = lot.qty_left
    PurchaseLine.objects.filter(pk=line.pk).update(voided_at=now)
    StockLot.objects.filter(pk=lot.pk).update(qty_left=0, voided_at=now)
    adjust_on_hand(lot.variant_id, -qty)
    record(
        kind=MovementKind.PURCHASE_FIX,
        variant_id=lot.variant_id,
        on_hand_delta=-qty,
        damaged_delta=0,
        batch=batch,
        user=who,
        lot_id=lot.pk,
        purchase_line_id=line.pk,
    )
    return qty


# ---- receive ------------------------------------------------------------------------------------


def _clean_lines(lines: Sequence[LineInput]) -> list[LineInput]:
    maximum = int(settings.STOCK_PURCHASE_MAX_LINES)
    if not 1 <= len(lines) <= maximum:
        raise ValidationFailed(
            errors={"lines": [Msg(gettext_noop("Add from 1 to %(n)d products."), n=maximum)]}
        )
    seen: set[int] = set()
    for i, line in enumerate(lines):
        problems: dict[str, list[str]] = {}
        for field, check in (("qty", check_qty), ("unit_cost", check_unit_cost)):
            try:
                check(getattr(line, field), field)
            except ValidationFailed as exc:
                problems.update({f"lines.{i}.{k}": v for k, v in exc.errors.items()})
        if line.variant_id in seen:
            problems[f"lines.{i}.variant"] = [gettext_noop("This product is already in the list.")]
        seen.add(line.variant_id)
        if problems:
            raise ValidationFailed(errors=problems)
    return list(lines)


def _replay(entry_key: UUID, actor: Actor) -> Purchase | None:
    """S5: an entry_key is looked up only among the caller's own purchases; another user's key
    is a generic 409 that reveals nothing."""
    row = Purchase.objects.filter(entry_key=entry_key).first()
    if row is None:
        return None
    if row.created_by_id != author_id(actor):
        raise DuplicateEntryError(gettext_noop("This entry was already used."))
    return row


def _insert_header(who: Actor, entry_key: UUID, **fields: Any) -> Purchase | None:
    """Savepoint insert: None when another request won the UNIQUE(entry_key) race."""
    try:
        with transaction.atomic():
            return Purchase.objects.create(
                entry_key=entry_key,
                created_by=None if who is SYSTEM else who,
                **fields,
            )
    except IntegrityError:
        if Purchase.objects.filter(entry_key=entry_key).exists():
            return None
        raise


def _write_lines(purchase: Purchase, lines: Sequence[LineInput], who: Actor) -> None:
    batch = uuid4()
    for position, item in enumerate(lines):
        line = PurchaseLine.objects.create(
            purchase=purchase,
            variant_id=item.variant_id,
            position=position,
            qty=item.qty,
            unit_cost=item.unit_cost,
        )
        add_lot(purchase, line, item, who=who, batch=batch)


def add_lot(
    purchase: Purchase, line: PurchaseLine, item: LineInput, *, who: Actor, batch: UUID
) -> StockLot:
    """The lot of a line plus its on_hand counter and `purchase_in` movement."""
    lot = StockLot.objects.create(
        variant_id=item.variant_id,
        purchase_line=line,
        source=LotSource.PURCHASE,
        received_on=purchase.date,
        qty_in=item.qty,
        qty_left=item.qty,
        unit_cost=item.unit_cost,
        cost_includes_vat=purchase.rates_include_vat,
    )
    adjust_on_hand(item.variant_id, item.qty)
    record(
        kind=MovementKind.PURCHASE_IN,
        variant_id=item.variant_id,
        on_hand_delta=item.qty,
        damaged_delta=0,
        batch=batch,
        user=who,
        lot_id=lot.pk,
        purchase_line_id=line.pk,
    )
    return lot


_BILL_NEEDED = gettext_noop("Type the bill total: the rates of this purchase exclude IVA.")


@dataclass(frozen=True)
class _EntryPayment:
    method: str
    amount: Decimal  # 0 = nothing to record (a free purchase paid "in full")
    reference: str


def _clean_payment(
    lines: Sequence[LineInput], bill_total: Decimal | None, payment: PaymentInput | None
) -> _EntryPayment | None:
    """The bill total and the entry payment, checked against the posted lines before any lock."""
    if bill_total is not None:
        check_credit(bill_total, "bill_total")
    lines_total = sum((i.qty * i.unit_cost for i in lines), Decimal("0.00"))
    payable = check_payable(
        lines_total if bill_total is None else bill_total,
        "bill_total" if bill_total is not None else "lines",
    )
    if payment is None:
        return None
    method = check_method(payment.method)
    reference = clean_reference(payment.reference)
    if payment.amount is None:
        return _EntryPayment(method, payable, reference)
    amount = check_payment_amount(payment.amount, "pay_amount")
    if amount > payable:
        raise ValidationFailed(
            errors={"pay_amount": [gettext_noop("This is more than the amount to pay.")]}
        )
    return _EntryPayment(method, amount, reference)


def _pay_on_entry(
    purchase: Purchase, pay: _EntryPayment | None, who: Actor
) -> dict[str, str] | None:
    """The payment made with the purchase, dated the purchase date. Returns the log part."""
    if pay is None or pay.amount <= 0:
        return None
    insert_payment(
        purchase,
        who=who,
        entry_key=uuid4(),
        paid_on=purchase.date,
        method=pay.method,
        amount=pay.amount,
        reference=pay.reference,
    )
    return {"method": pay.method, "amount": str(pay.amount)}


def receive_purchase(
    *,
    actor: Actor | None,
    entry_key: UUID,
    supplier_id: int | None,
    date: date_type,
    invoice_ref: str = "",
    note: str = "",
    lines: Sequence[LineInput],
    expected_rates_include_vat: bool | None = None,
    bill_total: Decimal | None = None,
    payment: PaymentInput | None = None,
) -> tuple[Purchase, bool]:
    """Book a purchase: (purchase, created). The same `entry_key` from the same user returns the
    first purchase with created=False; another user's key raises DuplicateEntryError. The IVA
    mode is copied from ShopSettings; `expected_rates_include_vat` (the chip the user saw) that
    differs raises StaleEditError (L2).

    plan-018: `bill_total` is what the supplier is paid when it differs from the lines (required
    when the rates exclude IVA). `payment` is what was paid with the purchase (None = not paid
    yet; `amount=None` = the whole amount to pay). Money is checked before any lock, so a refused
    payment burns no purchase number."""
    require_actor(actor)
    if actor is None:
        raise PermissionDeniedError(gettext_noop("A staff or owner actor is required."))
    if not isinstance(entry_key, UUID):
        raise TypeError("entry_key must be a UUID")
    if (found := _replay(entry_key, actor)) is not None:
        return found, False
    ref, text = clean_text(invoice_ref, note)
    check_date(date)
    clean = _clean_lines(lines)
    if expected_rates_include_vat is False and bill_total is None:
        # first, before the payment amount is compared with a lines total typed without IVA
        raise ValidationFailed(errors={"bill_total": [_BILL_NEEDED]})
    pay = _clean_payment(clean, bill_total, payment)
    with transaction.atomic():
        lock_stock(item.variant_id for item in clean)
        who = fresh_actor(actor)
        if (found := _replay(entry_key, who)) is not None:
            return found, False
        include_vat = get_settings().purchase_rates_include_vat
        if expected_rates_include_vat is not None and expected_rates_include_vat != include_vat:
            raise StaleEditError(gettext_noop("The IVA setting changed. Check the rates."))
        check_supplier(supplier_id)
        if not include_vat and bill_total is None:
            raise ValidationFailed(errors={"bill_total": [_BILL_NEEDED]})
        purchase = _insert_header(
            who,
            entry_key,
            supplier_id=supplier_id,
            date=date,
            invoice_ref=ref,
            note=text,
            rates_include_vat=include_vat,
            bill_total=bill_total,
        )
        if purchase is None:
            found = _replay(entry_key, who)
            if found is None:
                raise RuntimeError("entry_key conflict without a row")
            return found, False
        _write_lines(purchase, clean, who)
        paid = _pay_on_entry(purchase, pay, who)
        refresh_pay_state(purchase)
        skus = dict(
            Variant.objects.filter(pk__in=[i.variant_id for i in clean]).values_list("pk", "sku")
        )
        log(
            who,
            "stock.purchase_created",
            object_type="stock.purchase",
            object_id=purchase.pk,
            data={
                "supplier_id": supplier_id,
                "date": date.isoformat(),
                "rates_include_vat": include_vat,
                "bill_total": None if bill_total is None else str(bill_total),
                "payment": paid,
                "lines": [
                    {
                        "variant_id": i.variant_id,
                        "sku": skus[i.variant_id],
                        "qty": i.qty,
                        "unit_cost": str(i.unit_cost),
                    }
                    for i in clean
                ],
            },
        )
    return purchase, True


# ---- void ---------------------------------------------------------------------------------------


def clean_reason(reason: str) -> str:
    text = (reason or "").strip()
    if not 3 <= len(text) <= 300:
        raise ValidationFailed(
            errors={"reason": [gettext_noop("Write a reason of 3 to 300 characters.")]}
        )
    return text


def void_purchase(
    purchase_id: int, *, actor: Actor | None, loaded_at: datetime, reason: str
) -> Purchase:
    """Cancel a whole purchase: only while no lot is used and its units are free (not reserved).
    Lines and lots are voided softly; the stock goes back through `purchase_fix` movements."""
    require_actor(actor)
    text = clean_reason(reason)
    with transaction.atomic():
        purchase = Purchase.objects.select_for_update(of=("self",)).get(pk=purchase_id)
        who = fresh_actor(actor)
        if who is SYSTEM:
            raise PermissionDeniedError(gettext_noop("A person must void a purchase."))
        check_may_change(purchase, who)
        if purchase.confirmed_at is not None and not is_owner(who):
            raise PermissionDeniedError(
                gettext_noop("Only the owner can void a confirmed purchase.")
            )
        if purchase.updated_at != loaded_at:
            raise StaleEditError(gettext_noop("This purchase was changed by someone else."))
        state = lock_state(purchase.pk)
        if any(state.is_touched(lot) for _, lot in state.rows):
            raise LockedError(gettext_noop("Some of this stock was already used."))
        decreases: dict[int, int] = {}
        for _, lot in state.rows:
            decreases[lot.variant_id] = decreases.get(lot.variant_id, 0) + lot.qty_left
        check_available(state.stocks, decreases)
        now, batch = timezone.now(), uuid4()
        total = sum(void_line(ln, lot, batch=batch, who=who, now=now) for ln, lot in state.rows)
        # plan-018: its payments go with it; the payment state stays as it was (frozen).
        payments, paid = void_live_payments(purchase, who=who, now=now, reason=text)
        purchase.voided_at, purchase.voided_by, purchase.void_reason = now, who, text
        purchase.save(update_fields=["voided_at", "voided_by", "void_reason", "updated_at"])
        log(
            who,
            "stock.purchase_voided",
            object_type="stock.purchase",
            object_id=purchase.pk,
            data={"lines": len(state.rows), "qty": total, "payments": payments, "paid": str(paid)},
        )
    return purchase


_NEED_BILL_TO_CONFIRM = gettext_noop(
    "Rates are typed without IVA: set the bill total (Edit) before confirming."
)


def confirm_purchase(purchase_id: int, *, actor: Actor | None, loaded_at: datetime) -> Purchase:
    """plan-019: lock a purchase against edits. Stock and payments do not change. Allowed to the
    owner, or to the staff author inside the edit window (the edit rule); final (no unconfirm).
    Raises PermissionDeniedError, LockedError (voided, already confirmed, window closed),
    StaleEditError, ValidationFailed (rates without IVA and no bill total)."""
    require_actor(actor)
    with transaction.atomic():
        purchase = Purchase.objects.select_for_update(of=("self",)).get(pk=purchase_id)
        who = fresh_actor(actor)
        if who is SYSTEM:
            raise PermissionDeniedError(gettext_noop("A person must confirm a purchase."))
        check_may_change(purchase, who)
        if purchase.confirmed_at is not None:
            raise LockedError(gettext_noop("This purchase is already confirmed."))
        if purchase.updated_at != loaded_at:
            raise StaleEditError(gettext_noop("This purchase was changed by someone else."))
        if not purchase.rates_include_vat and purchase.bill_total is None:
            # the bill total is set only through Edit, and payments need it
            raise ValidationFailed(errors={"__all__": [_NEED_BILL_TO_CONFIRM]})
        purchase.confirmed_at, purchase.confirmed_by = timezone.now(), who
        purchase.save(update_fields=["confirmed_at", "confirmed_by", "updated_at"])
        log(who, "stock.purchase_confirmed", object_type="stock.purchase", object_id=purchase.pk)
    return purchase
