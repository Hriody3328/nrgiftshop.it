"""The supplier-payment state of a purchase (plan-018).

A leaf module: it imports models, rules, the purchase money selector and `_common` only, so
`purchases`, `purchase_edit` and `purchase_payments` can all use it. Every function runs inside
the caller's transaction, under the Purchase row lock (H4: the Purchase row is the first lock).
"""

from collections.abc import Iterable
from datetime import date as date_type
from decimal import Decimal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.core.money import quantize_money

from .. import rules
from ..errors import ValidationFailed
from ..models import (
    MAX_CREDIT,
    PayState,
    Purchase,
    PurchasePayment,
    SupplierPayment,
    SupplierPayMethod,
)
from ..selectors.purchases import with_money
from ._common import SYSTEM, Actor, check_credit

MAX_PAYMENTS = 50  # payment rows per purchase, voided ones included
MAX_REFERENCE = 80


def check_method(method: str) -> str:
    if method not in SupplierPayMethod.values:
        raise ValidationFailed(errors={"method": [gettext_noop("Choose a payment type.")]})
    return method


def check_payment_amount(amount: Decimal, field: str = "amount") -> Decimal:
    """0 < amount < 10^8, finite, at most 2 decimals. Floats raise TypeError."""
    value = check_credit(amount, field)
    if value <= 0:
        raise ValidationFailed(errors={field: [gettext_noop("Enter an amount above zero.")]})
    return quantize_money(value)  # "4" -> "4.00" in the log, as stored


def check_payable(payable: Decimal, field: str = "bill_total") -> Decimal:
    """A payment row holds less than 10^8: a larger amount to pay is refused up front."""
    if payable >= MAX_CREDIT:
        raise ValidationFailed(errors={field: [gettext_noop("This amount is out of range.")]})
    return payable


def clean_reference(text: str, field: str = "reference") -> str:
    ref = " ".join((text or "").split())
    if len(ref) > MAX_REFERENCE:
        raise ValidationFailed(
            errors={field: [gettext_noop("Use at most 80 characters on one line.")]}
        )
    return ref


def money_state(purchase_id: int) -> tuple[Decimal, Decimal]:
    """(payable, paid) of a purchase the caller holds locked."""
    qs = with_money(Purchase.objects.filter(pk=purchase_id))
    row = qs.values("payable", "paid").get()  # type: ignore[misc]
    return row["payable"], row["paid"]


def refresh_pay_state(purchase: Purchase, *, touch: bool = False) -> str:
    """Store the state that the lines, the bill total and the live payments give. A voided
    purchase keeps its state (frozen at the void). An old `untracked` purchase starts tracking
    with its first payment row. `touch` also moves `updated_at`, so a form left open on the
    purchase gets a stale-edit error instead of acting on old payments."""
    if purchase.voided_at is not None:
        return purchase.pay_state
    payable, paid = money_state(purchase.pk)
    tracked = (
        purchase.pay_state != PayState.UNTRACKED
        or PurchasePayment.objects.filter(purchase_id=purchase.pk).exists()
    )
    state = rules.pay_state(payable, paid, tracked=tracked)
    fields: dict[str, object] = {}
    if state != purchase.pay_state:
        fields["pay_state"] = state
    if touch:
        fields["updated_at"] = timezone.now()
    if fields:
        Purchase.objects.filter(pk=purchase.pk).update(**fields)
        for name, value in fields.items():
            setattr(purchase, name, value)
    return state


def refresh_pay_states(purchase_ids: Iterable[int], *, touch: bool = True) -> dict[int, str]:
    """`refresh_pay_state` for many purchases the caller holds locked: one `with_money` query, one
    more only when an untracked purchase is among them, and one UPDATE per resulting state. Rows
    whose state is unchanged are written only to move `updated_at` (`touch`, as plan-018: a form
    left open gets a stale-edit error). Voided purchases are skipped (frozen). Returns
    {purchase id: state} of the live ones."""
    ids = sorted(set(purchase_ids))
    if not ids:
        return {}
    rows = list(
        with_money(Purchase.objects.filter(pk__in=ids, voided_at__isnull=True))
        .order_by("pk")
        .values("pk", "pay_state", "payable", "paid")  # type: ignore[misc]
    )
    untracked = [r["pk"] for r in rows if r["pay_state"] == PayState.UNTRACKED]
    started = (
        set(
            PurchasePayment.objects.filter(purchase_id__in=untracked).values_list(
                "purchase_id", flat=True
            )
        )
        if untracked
        else set()
    )
    now = timezone.now()
    new_states: dict[int, str] = {}
    by_state: dict[str, list[int]] = {}
    unchanged: list[int] = []
    for r in rows:
        tracked = r["pay_state"] != PayState.UNTRACKED or r["pk"] in started
        state = rules.pay_state(r["payable"], r["paid"], tracked=tracked)
        new_states[r["pk"]] = state
        if state != r["pay_state"]:
            by_state.setdefault(state, []).append(r["pk"])
        else:
            unchanged.append(r["pk"])
    for state, state_ids in by_state.items():
        fields: dict[str, object] = {"pay_state": state}
        if touch:
            fields["updated_at"] = now
        Purchase.objects.filter(pk__in=state_ids).update(**fields)
    if touch and unchanged:
        Purchase.objects.filter(pk__in=unchanged).update(updated_at=now)
    return new_states


def insert_payment(
    purchase: Purchase,
    *,
    who: Actor,
    entry_key: UUID,
    paid_on: date_type,
    method: str,
    amount: Decimal,
    reference: str,
    supplier_payment: SupplierPayment | None = None,
) -> PurchasePayment | None:
    """Savepoint insert: None when another request won the UNIQUE(entry_key) race. With
    `supplier_payment` the row is an allocation of that header (plan-020): date, type and
    reference must equal the header's (a DB trigger checks)."""
    try:
        with transaction.atomic():
            return PurchasePayment.objects.create(
                purchase=purchase,
                paid_on=paid_on,
                method=method,
                amount=amount,
                reference=reference,
                supplier_payment=supplier_payment,
                entry_key=entry_key,
                created_by=None if who is SYSTEM else who,
            )
    except IntegrityError:
        if PurchasePayment.objects.filter(entry_key=entry_key).exists():
            return None
        raise
