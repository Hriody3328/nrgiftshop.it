"""The supplier-payment state of a purchase (plan-018).

A leaf module: it imports models, rules, the purchase money selector and `_common` only, so
`purchases`, `purchase_edit` and `purchase_payments` can all use it. Every function runs inside
the caller's transaction, under the Purchase row lock (H4: the Purchase row is the first lock).
"""

from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.core.money import quantize_money

from .. import rules
from ..errors import ValidationFailed
from ..models import MAX_CREDIT, PayState, Purchase, PurchasePayment, SupplierPayMethod
from ..selectors.purchases import with_money
from ._common import SYSTEM, Actor, check_credit

MAX_PAYMENTS = 50  # payment rows per purchase, voided ones included
MAX_REFERENCE = 80


@dataclass(frozen=True)
class PaymentInput:
    """The payment made with a new purchase. `amount=None` pays the whole amount to pay."""

    method: str
    amount: Decimal | None = None
    reference: str = ""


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


def insert_payment(
    purchase: Purchase,
    *,
    who: Actor,
    entry_key: UUID,
    paid_on: date_type,
    method: str,
    amount: Decimal,
    reference: str,
) -> PurchasePayment | None:
    """Savepoint insert: None when another request won the UNIQUE(entry_key) race."""
    try:
        with transaction.atomic():
            return PurchasePayment.objects.create(
                purchase=purchase,
                paid_on=paid_on,
                method=method,
                amount=amount,
                reference=reference,
                entry_key=entry_key,
                created_by=None if who is SYSTEM else who,
            )
    except IntegrityError:
        if PurchasePayment.objects.filter(entry_key=entry_key).exists():
            return None
        raise


def void_live_payments(
    purchase: Purchase, *, who: Actor, now: datetime, reason: str
) -> tuple[int, Decimal]:
    """Void every live payment of a purchase that is being voided: (count, amount)."""
    rows = list(
        PurchasePayment.objects.select_for_update(of=("self",))
        .filter(purchase_id=purchase.pk, voided_at__isnull=True)
        .order_by("id")
    )
    if rows:
        PurchasePayment.objects.filter(pk__in=[r.pk for r in rows]).update(
            voided_at=now, voided_by=who, void_reason=reason
        )
    return len(rows), sum((r.amount for r in rows), Decimal("0.00"))
