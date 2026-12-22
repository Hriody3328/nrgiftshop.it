"""Pay a supplier once for several purchases, and void such a payment (plan-020).

A payment is a header (`SupplierPayment`) plus one allocation (`PurchasePayment` with
`supplier_payment` set) per ticked purchase. The part of the amount that no live allocation holds
is the supplier's credit (derived, never stored).

Global lock order (also written next to H4 in plan-004):
    Supplier (FOR NO KEY UPDATE) -> Purchase rows, id ascending, in ONE query -> stock rows ->
    lines / lots -> PurchasePayment rows.
The Supplier lock is always `no_key`: `update_purchase` takes FOR KEY SHARE on the supplier at
commit (its FK check), and a plain FOR UPDATE here would deadlock with it. Credit is *consumed*
(paid out on purchases) only while holding the Supplier lock; it only *grows* (a void or a trim)
without it, and growing can never oversell it. The deferred DB trigger is a last check, not the
concurrency guard.

Owner only (D3: it shows the money of every purchase of the supplier). No amounts in messages (S2).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date as date_type
from decimal import Decimal
from uuid import UUID, uuid5

from django.db import IntegrityError, transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.translation import gettext_noop

from .. import rules
from ..errors import (
    DuplicateEntryError,
    LockedError,
    StaleEditError,
    ValidationFailed,
)
from ..models import Purchase, PurchasePayment, SupplierPayment, SupplierPayOrigin
from ..selectors.purchases import with_money
from ..selectors.supplier_payments import (
    CreditPart,
    credit_parts_with_cost,
    supplier_credit_with_cost,
)
from ._common import SYSTEM, Actor, check_credit, fresh_actor, log, require_actor, require_owner
from .credit import lock_supplier
from .pay_state import (
    MAX_PAYMENTS,
    check_method,
    check_payment_amount,
    clean_reference,
    insert_payment,
    refresh_pay_states,
)
from .purchases import author_id, check_date, clean_reason

# an allocation row is shown to staff on their purchase page: it never carries the owner's text
_ALLOC_VOID_REASON = gettext_noop("Supplier payment voided")
MAX_ALLOCATIONS = 200  # purchases in one payment: the screen lists at most this many (AC2)
_RETURN_OWNS = gettext_noop("This credit comes from a return: void the return.")
_REFUND_NEEDS = gettext_noop("Void the refund first.")
_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Allocation:
    """One ticked purchase of the posted form: what to place on it and the due the page showed."""

    purchase_id: int
    amount: Decimal
    due_seen: Decimal


@dataclass(frozen=True)
class Reopened:
    """A purchase that owes `amount` again because a supplier payment was voided."""

    purchase_id: int
    number: str
    amount: Decimal


@dataclass(frozen=True)
class VoidResult:
    payment: SupplierPayment
    voided: bool  # False: it was already voided (nothing changed)
    reopened: tuple[Reopened, ...]


def allocation_key(entry_key: UUID, purchase_id: int, n: int = 0) -> UUID:
    """The key of the n-th allocation a header holds on a purchase (voided ones counted)."""
    return uuid5(entry_key, f"{purchase_id}:{n}")


def locked_credit_parts(supplier_id: int) -> list[CreditPart]:
    """The live supplier payments that still hold credit, oldest first (paid_on, id), with their
    free part. Call it inside a transaction that already holds `lock_supplier(supplier_id)`:
    without the lock another request may consume the same credit (A2 uses it in
    `receive_purchase` to place credit on a new purchase)."""
    return credit_parts_with_cost(supplier_id)


def locked_credit(supplier_id: int) -> Decimal:
    """The supplier's NET credit (after live refunds, plan-021), one statement (same lock rule)."""
    return supplier_credit_with_cost(supplier_id)


def _replay(entry_key: UUID, actor: Actor, supplier_id: int) -> SupplierPayment | None:
    """S5: a key is found only among the caller's own payments to this supplier; another user's
    key, or the caller's key used for another supplier, is a 409 that reveals nothing."""
    row = SupplierPayment.objects.filter(entry_key=entry_key).first()
    if row is None:
        return None
    if row.created_by_id != author_id(actor) or row.supplier_id != supplier_id:
        raise DuplicateEntryError(gettext_noop("This entry was already used."))
    return row


def _check_paid_on(value: date_type) -> date_type:
    try:
        return check_date(value)
    except ValidationFailed as exc:  # the rule of a purchase date, shown at its own field
        raise ValidationFailed(errors={"paid_on": exc.errors.get("date", [])}) from exc


def _insert_header(
    supplier_id: int,
    *,
    who: Actor,
    entry_key: UUID,
    paid_on: date_type,
    method: str,
    amount: Decimal,
    reference: str,
) -> SupplierPayment | None:
    """Savepoint insert: None when another request won the UNIQUE(entry_key) race."""
    try:
        with transaction.atomic():
            return SupplierPayment.objects.create(
                supplier_id=supplier_id,
                paid_on=paid_on,
                method=method,
                amount=amount,
                reference=reference,
                entry_key=entry_key,
                created_by=None if who is SYSTEM else who,
            )
    except IntegrityError:
        if SupplierPayment.objects.filter(entry_key=entry_key).exists():
            return None
        raise


def _clean_allocations(rows: Sequence[Allocation], amount: Decimal) -> list[Allocation]:
    """Shape and money checks that need no database: positive amounts, no purchase twice, the
    placed sum within the typed amount (the rest is credit)."""
    if len(rows) > MAX_ALLOCATIONS:
        raise ValidationFailed(
            errors={"allocations": [gettext_noop("Too many purchases in one payment.")]}
        )
    seen: set[int] = set()
    cleaned: list[Allocation] = []
    for row in rows:
        if isinstance(row.purchase_id, bool) or not isinstance(row.purchase_id, int):
            raise TypeError("purchase_id must be an int")
        if row.purchase_id in seen:
            raise ValidationFailed(
                errors={"allocations": [gettext_noop("A purchase is listed twice.")]}
            )
        seen.add(row.purchase_id)
        cleaned.append(
            Allocation(
                row.purchase_id,
                check_payment_amount(row.amount, "allocations"),
                check_credit(row.due_seen, "allocations"),
            )
        )
    if sum((a.amount for a in cleaned), _ZERO) > amount:
        raise ValidationFailed(
            errors={
                "amount": [gettext_noop("The amount is less than what is placed on purchases.")]
            }
        )
    return cleaned


def pay_supplier(
    supplier_id: int,
    *,
    actor: Actor | None,
    entry_key: UUID,
    paid_on: date_type,
    method: str,
    amount: Decimal,
    reference: str = "",
    allocations: Sequence[Allocation] = (),
) -> tuple[SupplierPayment, bool]:
    """Record one payment to a supplier and place parts of it on purchases: (payment, created).

    `amount` must be at least the placed sum; the rest is the supplier's credit. The same key from
    the same user for the same supplier returns the first payment with created=False, whatever the
    new body says. Raises PermissionDeniedError (not the owner), DuplicateEntryError (another
    user's key, or another supplier), StaleEditError (a ticked purchase's due is no longer
    `due_seen`), LockedError (a purchase voided, or excl. IVA without a bill total),
    ValidationFailed (bad amount, date, type, reference, a purchase that is not this supplier's,
    a part above the due, too many payments on a purchase). Supplier.DoesNotExist for a bad id.
    """
    require_actor(actor)
    require_owner(actor, gettext_noop("Paying a supplier"))
    if not isinstance(entry_key, UUID):
        raise TypeError("entry_key must be a UUID")
    if (found := _replay(entry_key, actor, supplier_id)) is not None:  # type: ignore[arg-type]
        return found, False
    value = check_payment_amount(amount)
    check_method(method)
    ref = clean_reference(reference)
    _check_paid_on(paid_on)
    parts = _clean_allocations(allocations, value)
    ids = sorted(a.purchase_id for a in parts)
    with transaction.atomic():
        lock_supplier(supplier_id)  # 1. the Supplier row, no_key
        who = fresh_actor(actor, owner_only=True, what=gettext_noop("Paying a supplier"))
        # A second tap waited on the lock while the first one committed: it gets the first payment.
        if (found := _replay(entry_key, who, supplier_id)) is not None:
            return found, False
        # 2. the ticked purchases, ONE query, id ascending
        purchases = {
            p.pk: p
            for p in Purchase.objects.select_for_update(of=("self",))
            .filter(pk__in=ids)
            .order_by("pk")
        }
        _check_purchases(purchases, ids, supplier_id)
        money = _money(ids)
        counts = {
            r["purchase_id"]: r["n"]
            for r in PurchasePayment.objects.filter(purchase_id__in=ids)
            .values("purchase_id")
            .annotate(n=Count("id"))
            .order_by()
        }
        for part in parts:
            payable, paid = money[part.purchase_id]
            left = rules.due(payable, paid)
            if left != part.due_seen:
                raise StaleEditError(gettext_noop("The amounts changed since you opened this."))
            if part.amount > left:
                raise ValidationFailed(
                    errors={"allocations": [gettext_noop("This is more than what is due.")]}
                )
            if counts.get(part.purchase_id, 0) >= MAX_PAYMENTS:
                raise ValidationFailed(
                    errors={"allocations": [gettext_noop("This purchase has too many payments.")]}
                )
        header = _insert_header(
            supplier_id,
            who=who,
            entry_key=entry_key,
            paid_on=paid_on,
            method=method,
            amount=value,
            reference=ref,
        )
        if header is None:  # lost the UNIQUE(entry_key) race
            found = _replay(entry_key, who, supplier_id)
            if found is None:
                raise RuntimeError("entry_key conflict without a row")
            return found, False
        for part in parts:
            row = insert_payment(
                purchases[part.purchase_id],
                who=who,
                entry_key=allocation_key(entry_key, part.purchase_id),
                paid_on=paid_on,
                method=method,
                amount=part.amount,
                reference=ref,
                supplier_payment=header,
            )
            if row is None:
                raise RuntimeError("allocation key conflict")
        refresh_pay_states(ids)
        placed = sum((a.amount for a in parts), _ZERO)
        log(
            who,
            "stock.supplier_payment_added",
            object_type="stock.supplier",
            object_id=supplier_id,
            data={
                "payment_id": header.pk,
                "method": method,
                "amount": str(value),
                "paid_on": paid_on.isoformat(),
                "purchase_ids": ids,
                "credit": str(value - placed),
            },
        )
    return header, True


def _check_purchases(purchases: dict[int, Purchase], ids: list[int], supplier_id: int) -> None:
    """Every ticked purchase exists, is this supplier's, is live and can be paid. A purchase of
    another supplier is reported like a missing one (it reveals nothing)."""
    if len(purchases) != len(ids) or any(p.supplier_id != supplier_id for p in purchases.values()):
        raise ValidationFailed(
            errors={"allocations": [gettext_noop("Choose purchases of this supplier.")]}
        )
    for purchase in purchases.values():
        if purchase.voided_at is not None:
            raise LockedError(gettext_noop("This purchase was voided."))
        if not purchase.rates_include_vat and purchase.bill_total is None:
            raise LockedError(
                gettext_noop("Set the bill total first: the rates of this purchase exclude IVA.")
            )


def _money(ids: list[int]) -> dict[int, tuple[Decimal, Decimal]]:
    """{purchase id: (payable, paid)} for purchases the caller holds locked, one query."""
    if not ids:
        return {}
    rows = with_money(Purchase.objects.filter(pk__in=ids)).values(  # type: ignore[misc]
        "pk", "payable", "paid"
    )
    return {r["pk"]: (r["payable"], r["paid"]) for r in rows}


def void_supplier_payment(payment_id: int, *, actor: Actor | None, reason: str) -> VoidResult:
    """Void a supplier payment as a whole (owner, reason required): every live allocation is
    voided with it and the pay states are recomputed. A payment voided before returns
    voided=False. `reopened` lists what each purchase owes again (the page shows it).
    Raises PermissionDeniedError, ValidationFailed (reason), SupplierPayment.DoesNotExist,
    LockedError (plan-021: the header comes from a return, or a live refund needs its credit).

    Lock order: Supplier -> header -> the purchases of its live allocations (id ascending, one
    query) -> its live allocations RE-SELECTED FOR UPDATE: a trim may have replaced a row between
    the read and the lock, so the ids are read once to know which purchases to lock and the rows
    are read again under those locks."""
    require_actor(actor)
    require_owner(actor, gettext_noop("Voiding a supplier payment"))
    text = clean_reason(reason)
    with transaction.atomic():
        supplier_id = SupplierPayment.objects.values_list("supplier_id", flat=True).get(
            pk=payment_id
        )
        lock_supplier(supplier_id)
        header = SupplierPayment.objects.select_for_update(no_key=True, of=("self",)).get(
            pk=payment_id
        )
        who = fresh_actor(actor, owner_only=True, what=gettext_noop("Voiding a supplier payment"))
        if header.voided_at is not None:
            return VoidResult(header, False, ())
        if header.origin == SupplierPayOrigin.RETURN:  # plan-021: its return owns it
            raise LockedError(_RETURN_OWNS)
        if supplier_credit_with_cost(supplier_id, excluding_header=header.pk) < 0:
            raise LockedError(_REFUND_NEEDS)
        ids = sorted(
            set(
                PurchasePayment.objects.filter(
                    supplier_payment_id=header.pk, voided_at__isnull=True
                ).values_list("purchase_id", flat=True)
            )
        )
        purchases = {
            p.pk: p
            for p in Purchase.objects.select_for_update(of=("self",))
            .filter(pk__in=ids)
            .order_by("pk")
        }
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
        SupplierPayment.objects.filter(pk=header.pk).update(
            voided_at=now, voided_by=who, void_reason=text
        )
        header.voided_at, header.voided_by, header.void_reason = now, who, text
        back: dict[int, Decimal] = {}
        for row in live:
            back[row.purchase_id] = back.get(row.purchase_id, _ZERO) + row.amount
        touched = sorted({r.purchase_id for r in live} | set(ids))
        refresh_pay_states(touched)
        reopened = tuple(
            Reopened(pid, purchases[pid].number, amount)
            for pid, amount in sorted(back.items())
            if pid in purchases and purchases[pid].voided_at is None
        )
        log(
            who,
            "stock.supplier_payment_voided",
            object_type="stock.supplier",
            object_id=supplier_id,
            data={
                "payment_id": header.pk,
                "amount": str(header.amount),
                "purchase_ids": sorted(back),
            },
        )
    return VoidResult(header, True, reopened)
