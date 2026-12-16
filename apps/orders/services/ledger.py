"""The payment ledger writers (D0004, F7-F8, O9, V14, V26). Append-only rows; every writer takes
the Order row lock FIRST, then fires `on_ledger_changed` (auto confirm, deposit, end of cancel).

plan-005 code writes ONLY non-PayPal rows (cash, card terminal, bank transfer). PayPal rows
come from plan-006 through `ledger_paypal` after the verification gate (D0006).
"""

from decimal import Decimal
from enum import StrEnum

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils.translation import gettext_noop

from apps.core.money import quantize_money

from .. import hooks
from ..errors import Msg, PaymentInFlight, PaymentRefused, ValidationFailed
from ..models import MAX_MONEY, Order, OrderCredit, OrderStatus, Payment, PaymentKind
from ..selectors import Balance, balance
from ._common import (
    Actor,
    add_event,
    forbid_own_order,
    fresh_actor,
    lock_order,
    log,
)
from .review import flag_review

__all__ = [
    "Balance",
    "StaffMethod",
    "balance",
    "record_credit",
    "record_manual_refund",
    "record_staff_payment",
    "reverse_staff_payment",
]


class StaffMethod(StrEnum):
    """The only methods plan-005 code may write (V26)."""

    CASH = "cash"
    CARD_TERMINAL = "card_terminal"
    BANK_TRANSFER = "bank_transfer"


PAYABLE = (OrderStatus.CONFIRMED, OrderStatus.SHIPPED, OrderStatus.READY_FOR_PICKUP)
REFERENCE_MAX = 100
NEEDS_REFERENCE = (StaffMethod.CARD_TERMINAL, StaffMethod.BANK_TRANSFER)


def parse_amount(value: object, field: str = "amount") -> Decimal:
    """A positive Decimal with at most 2 decimals. Floats are a programming error."""
    if isinstance(value, float) or not isinstance(value, Decimal | int | str):
        raise TypeError("Use Decimal for money, not float")
    try:
        amount = Decimal(value)
    except ArithmeticError:
        amount = Decimal("NaN")
    msg = Msg(gettext_noop("Enter a valid amount with at most 2 decimals."))
    if not amount.is_finite():
        raise ValidationFailed(errors={field: [msg]})
    if not 0 < amount < MAX_MONEY:  # before rounding: a huge value cannot be quantized at all
        raise ValidationFailed(errors={field: [Msg(gettext_noop("This amount is out of range."))]})
    try:
        exact = amount == quantize_money(amount)
    except ArithmeticError:
        exact = False
    if not exact:
        raise ValidationFailed(errors={field: [msg]})
    return amount


def parse_method(value: str) -> StaffMethod:
    try:
        return StaffMethod(value)
    except ValueError:
        raise PaymentRefused(
            Msg(gettext_noop("Staff can record cash, card terminal or bank transfer only."))
        ) from None


def parse_reference(method: StaffMethod, value: str) -> str:
    ref = " ".join((value or "").split())
    if method in NEEDS_REFERENCE and not ref:
        raise ValidationFailed(
            errors={"reference": [Msg(gettext_noop("A reference is required for this method."))]}
        )
    if len(ref) > REFERENCE_MAX:
        raise ValidationFailed(
            errors={"reference": [Msg(gettext_noop("The reference is too long."))]}
        )
    return ref


def insert_staff_payment(
    order: Order, method: StaffMethod, amount: Decimal, reference: str, actor: Actor
) -> Payment:
    """Write one staff payment row of a LOCKED order (status and balance already checked)."""
    try:
        with transaction.atomic():
            return Payment.objects.create(
                order=order,
                kind=PaymentKind.PAYMENT,
                method=method.value,
                amount=amount,
                reference=reference,
                recorded_by=actor if hasattr(actor, "pk") else None,
            )
    except IntegrityError:
        raise PaymentRefused(
            Msg(gettext_noop("This bank reference was already recorded on another payment."))
        ) from None


def record_staff_payment(
    order: Order | int, *, method: str, amount: Decimal, reference: str = "", actor: Actor
) -> Payment:
    """Cash / card terminal / bank transfer received by staff. Only on Confirmed, Shipped or
    Ready orders (O7: never on a New A/B order), amount > 0 and <= the balance, never on the
    actor's own order."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        staff_method = parse_method(method)
        value = parse_amount(amount)
        ref = parse_reference(staff_method, reference)
        if locked.status not in PAYABLE:
            raise PaymentRefused(
                Msg(
                    gettext_noop(
                        "Money can be recorded only on a confirmed, shipped or ready order."
                    )
                )
            )
        due = balance(locked).balance
        if value > due:
            raise PaymentRefused(Msg(gettext_noop("The amount is more than the balance.")))
        row = insert_staff_payment(locked, staff_method, value, ref, who)
        add_event(
            locked, "payment_recorded", actor=who, data={"payment_id": row.pk, "method": method}
        )
        log(
            who,
            "order.payment_recorded",
            locked,
            {"payment_id": row.pk, "method": staff_method.value},
        )
        hooks.fire_on_ledger_changed(locked)
        return row


def record_credit(order: Order | int, *, amount: Decimal, reason: str, actor: Actor) -> OrderCredit:
    """Owner only. Refused on New orders (V14), and Σ credits <= total."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor, owner_only=True, what="A credit")
        value = parse_amount(amount)
        text = reason.strip()
        if not text:
            raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
        if locked.status == OrderStatus.NEW:
            raise PaymentRefused(Msg(gettext_noop("Switch the order to pay-later or cancel it.")))
        forbid_own_order(locked, who)
        current = balance(locked)
        if value > current.balance:  # a credit only lowers what is still due
            raise PaymentRefused(
                Msg(gettext_noop("A credit cannot be more than the balance still to pay."))
            )
        if current.credits + value > locked.total:
            raise PaymentRefused(Msg(gettext_noop("Credits cannot be more than the order total.")))
        row = OrderCredit.objects.create(
            order=locked, amount=value, reason=text[:300], created_by=who
        )
        add_event(locked, "credit_recorded", actor=who, reason=text, data={"credit_id": row.pk})
        log(who, "order.credit_recorded", locked, {"credit_id": row.pk})
        hooks.fire_on_ledger_changed(locked)
        return row


def _lock_payment(payment_id: int) -> tuple[Order, Payment]:
    """Order lock first (the payment id only tells us which order), then the payment row."""
    order_id = Payment.objects.filter(pk=payment_id).values_list("order_id", flat=True).first()
    if order_id is None:
        raise ValidationFailed(errors={"payment": [Msg(gettext_noop("No such payment."))]})
    locked = lock_order(order_id)
    return locked, Payment.objects.get(pk=payment_id)


def _row_left(row: Payment) -> Decimal:
    """What of a payment row is not yet reversed or refunded."""
    taken = (
        Payment.objects.filter(
            related_payment_id=row.pk, kind__in=[PaymentKind.REVERSAL, PaymentKind.REFUND]
        ).aggregate(s=Sum("amount"))["s"]
        or 0
    )
    return row.amount - taken


def _check_row(row: Payment, amount: Decimal) -> None:
    if row.method == "paypal":
        raise PaymentRefused(
            Msg(gettext_noop("PayPal money is corrected through a PayPal refund only."))
        )
    if row.kind != PaymentKind.PAYMENT:
        raise PaymentRefused(Msg(gettext_noop("Only a payment row can be corrected.")))
    if amount > _row_left(row):
        raise PaymentRefused(
            Msg(gettext_noop("The amount is more than what is left of that payment."))
        )


def reverse_staff_payment(
    payment_id: int, *, amount: Decimal, reason: str, actor: Actor
) -> Payment:
    """Owner only; a non-PayPal payment row only; amount <= the row minus earlier reversals and
    refunds. Writes a reversal row (never edits the payment) and fires `on_reversal`."""
    with transaction.atomic():
        locked, row = _lock_payment(payment_id)
        who = fresh_actor(actor, owner_only=True, what="A reversal")
        value = parse_amount(amount)
        text = reason.strip()
        if not text:
            raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
        forbid_own_order(locked, who)
        _check_row(row, value)
        rev = Payment.objects.create(
            order=locked,
            kind=PaymentKind.REVERSAL,
            method=row.method,
            amount=value,
            reference=row.reference,
            related_payment=row,
            recorded_by=who if hasattr(who, "pk") else None,
            initiated_by=who if hasattr(who, "pk") else None,
            note=text[:300],
        )
        add_event(locked, "payment_reversed", actor=who, reason=text, data={"payment_id": rev.pk})
        log(who, "order.payment_reversed", locked, {"payment_id": rev.pk})
        hooks.fire_on_ledger_changed(locked)
        hooks.fire_on_reversal(locked)  # the profile lock (step 7) comes last
        return rev


def refund_credit_amounts(
    total: Decimal, credits: Decimal, balance_before: Decimal, value: Decimal
) -> tuple[Decimal, Decimal]:
    """(wanted, credit) of a refund of `value`, from the balance BEFORE the refund row (V15).
    The refund first absorbs any overpayment (balance < 0); only the rest is equalled by a
    credit, capped at what the total still allows. `wanted > credit` means the cap bit."""
    wanted = min(value, max(Decimal("0"), value + balance_before))
    return wanted, min(wanted, total - credits)


def record_manual_refund(payment_id: int, *, amount: Decimal, reason: str, actor: Actor) -> Payment:
    """Owner only; money handed back for a non-PayPal payment. Always with an equal credit, so
    the balance does not move (V15); the credit is capped at `total - Σ credits` and the order
    is flagged when the cap bites."""
    with transaction.atomic():
        locked, row = _lock_payment(payment_id)
        who = fresh_actor(actor, owner_only=True, what="A refund")
        value = parse_amount(amount)
        text = reason.strip()
        if not text:
            raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
        forbid_own_order(locked, who)
        _check_row(row, value)
        before = balance(locked)
        if value > before.paid:
            raise PaymentRefused(Msg(gettext_noop("The amount is more than what was paid.")))
        refund = Payment.objects.create(
            order=locked,
            kind=PaymentKind.REFUND,
            method=row.method,
            amount=value,
            reference=row.reference,
            related_payment=row,
            recorded_by=who if hasattr(who, "pk") else None,
            initiated_by=who if hasattr(who, "pk") else None,
            note=text[:300],
        )
        wanted, credit = refund_credit_amounts(locked.total, before.credits, before.balance, value)
        if credit > 0:
            OrderCredit.objects.create(order=locked, amount=credit, reason="refund", created_by=who)
        if credit < wanted:
            flag_review(locked, "credit_capped", who)
        add_event(locked, "manual_refund", actor=who, reason=text, data={"payment_id": refund.pk})
        log(who, "order.manual_refund", locked, {"payment_id": refund.pk})
        hooks.fire_on_ledger_changed(locked)
        return refund
