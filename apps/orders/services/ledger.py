"""The payment ledger writers (D0004, F7-F8, O9, V14, V26). Append-only rows; every writer takes
the Order row lock FIRST, then fires `on_ledger_changed` (auto confirm, deposit, end of cancel).

plan-005 code writes ONLY non-PayPal rows (cash, card terminal, bank transfer). PayPal rows
come from plan-006 through `ledger_paypal` after the verification gate (D0006).
"""

from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils.translation import gettext_noop

from apps.core.money import quantize_money

from .. import hooks
from ..emails import queue_customer_mail
from ..errors import Msg, PaymentInFlight, PaymentRefused, StaleOrder, ValidationFailed
from ..models import (
    MAX_MONEY,
    MoneyFormKey,
    Order,
    OrderCredit,
    OrderStatus,
    Payment,
    PaymentKind,
)
from ..selectors import Balance, balance
from ..tokens import LATE_REFUND_STATUSES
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
    "RefundCode",
    "StaffMethod",
    "allowed_refund_codes",
    "balance",
    "book_manual_refund",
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
    """Write one staff payment row of a LOCKED order (status and balance already checked) and
    queue the "Payment received" mail (Q10; dedupe on the payment id). Record payment and
    Collect & deliver both come through here. A counter sale (channel `store`) sends no mail."""
    try:
        with transaction.atomic():
            row = Payment.objects.create(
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
    if order.channel != "store":
        queue_customer_mail(
            order,
            "order_cash_received",
            {"number": order.number, "name": order.name, "amount": str(quantize_money(amount))},
            f"order-{order.pk}-cash-received-{row.pk}",
        )
    return row


def check_expected(**pairs: tuple[Decimal | None, Decimal]) -> None:
    """Money-panel guard (1): every given expected value must equal the live one (R1)."""
    if any(expected != live for expected, live in pairs.values()):
        raise StaleOrder()


def use_form_key(order: Order, form_key: UUID, action: str) -> None:
    """Money-panel guard (2): the one-time key is inserted in a savepoint inside the order lock;
    the primary key makes a second use fail. The row stays with the money row's transaction."""
    try:
        with transaction.atomic():
            MoneyFormKey.objects.create(key=form_key, order=order, action=action)
    except IntegrityError:
        raise StaleOrder(Msg(gettext_noop("This was already done."))) from None


def record_staff_payment(
    order: Order | int,
    *,
    method: str,
    amount: Decimal,
    reference: str = "",
    actor: Actor,
    expected_balance: Decimal | None = None,
) -> Payment:
    """Cash / card terminal / bank transfer received by staff. Only on Confirmed, Shipped or
    Ready orders (O7: never on a New A/B order), amount > 0 and <= the balance, never on the
    actor's own order. `expected_balance` (the balance the screen showed) is compared under the
    lock: a mismatch raises `StaleOrder`, so a double tap or a replay records once (S04)."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        if expected_balance is not None:
            check_expected(balance=(expected_balance, balance(locked).balance))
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


def record_credit(
    order: Order | int,
    *,
    amount: Decimal,
    reason: str,
    actor: Actor,
    expected_balance: Decimal,
    expected_paid: Decimal,
    form_key: UUID,
) -> OrderCredit:
    """Owner only. Refused on New orders (V14), and Σ credits <= total. The three money-panel
    guards are REQUIRED (R1): the stale check, then the one-time `form_key`, then the row."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor, owner_only=True, what="A credit")
        live = balance(locked)
        check_expected(balance=(expected_balance, live.balance), paid=(expected_paid, live.paid))
        use_form_key(locked, form_key, MoneyFormKey.Action.CREDIT)
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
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
        data = {"credit_id": row.pk, "form_key": str(form_key)}
        add_event(locked, "credit_recorded", actor=who, reason=text, data=data)
        log(who, "order.credit_recorded", locked, data)
        hooks.fire_on_ledger_changed(locked)
        return row


def _lock_payment(payment_id: int) -> tuple[Order, Payment]:
    """Order lock first (the payment id only tells us which order), then the payment row."""
    order_id = Payment.objects.filter(pk=payment_id).values_list("order_id", flat=True).first()
    if order_id is None:
        raise ValidationFailed(errors={"payment": [Msg(gettext_noop("No such payment."))]})
    locked = lock_order(order_id)
    return locked, Payment.objects.get(pk=payment_id)


def row_left(row: Payment) -> Decimal:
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
    if amount > row_left(row):
        raise PaymentRefused(
            Msg(gettext_noop("The amount is more than what is left of that payment."))
        )


def reverse_staff_payment(
    payment_id: int,
    *,
    amount: Decimal,
    reason: str,
    actor: Actor,
    expected_balance: Decimal,
    expected_paid: Decimal,
    expected_row_left: Decimal,
    form_key: UUID,
) -> Payment:
    """Owner only; a non-PayPal payment row only; amount <= the row minus earlier reversals and
    refunds. Allowed in any status (to fix a mistake) but never while a payment is in flight.
    Writes a reversal row (never edits the payment) and fires `on_reversal`. The money-panel
    guards are REQUIRED (R1)."""
    with transaction.atomic():
        locked, row = _lock_payment(payment_id)
        who = fresh_actor(actor, owner_only=True, what="A reversal")
        live = balance(locked)
        check_expected(
            balance=(expected_balance, live.balance),
            paid=(expected_paid, live.paid),
            row_left=(expected_row_left, row_left(row)),
        )
        use_form_key(locked, form_key, MoneyFormKey.Action.REVERSE)
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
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
        data = {"payment_id": rev.pk, "form_key": str(form_key)}
        add_event(locked, "payment_reversed", actor=who, reason=text, data=data)
        log(who, "order.payment_reversed", locked, data)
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


class RefundCode(StrEnum):
    """Why a manual refund is made (R5). The codes mirror the PayPal refund reasons; `late` is the
    same statuses as the PayPal `late` reason (Expired, Rejected, Cancelled), never a delivery."""

    CANCEL = "cancel"
    REFUSED = "refused"
    LATE = "late"
    CORRECTION = "correction"
    # plan-012: the return service only, through `book_manual_refund`. `allowed_refund_codes`
    # never yields it and `record_manual_refund` refuses it, so the money panel cannot use it.
    RETURN = "return"


def allowed_refund_codes(status: str, paid: Decimal, due: Decimal) -> tuple[str, ...]:
    """The reason codes a manual refund may use now (pure; the A4 form shows only these).
    `cancel` needs Cancelling, `refused` Delivery refused, `late` Expired / Rejected / Cancelled
    (the PayPal `late` statuses; a refund after a delivery waits for plan-012 returns, owner
    decision 2026-12-17), `correction` an overpayment (`paid > due`, where `due` is what the
    order still owes after credits, i.e. `total - credits`). A live Confirmed / Shipped / Ready
    order allows none."""
    codes: list[str] = []
    if status == OrderStatus.CANCELLING:
        codes.append(RefundCode.CANCEL.value)
    if status == OrderStatus.DELIVERY_REFUSED:
        codes.append(RefundCode.REFUSED.value)
    if status in LATE_REFUND_STATUSES:
        codes.append(RefundCode.LATE.value)
    if paid > due:
        codes.append(RefundCode.CORRECTION.value)
    return tuple(codes)


def record_manual_refund(
    payment_id: int,
    *,
    amount: Decimal,
    reason: str,
    reason_code: str,
    actor: Actor,
    expected_balance: Decimal,
    expected_paid: Decimal,
    expected_row_left: Decimal,
    form_key: UUID,
) -> Payment:
    """Owner only; money handed back for a non-PayPal payment. Always with an equal credit, so
    the balance does not move (V15); the credit is capped at `total - Σ credits` and the order
    is flagged when the cap bites. Limits (R5): `reason_code` must be in `allowed_refund_codes`
    for the live order, no payment in flight, amount <= row left, and for `correction` amount <=
    the overpaid part. The money-panel guards are REQUIRED (R1)."""
    with transaction.atomic():
        locked, row = _lock_payment(payment_id)
        who = fresh_actor(actor, owner_only=True, what="A refund")
        before = balance(locked)
        check_expected(
            balance=(expected_balance, before.balance),
            paid=(expected_paid, before.paid),
            row_left=(expected_row_left, row_left(row)),
        )
        use_form_key(locked, form_key, MoneyFormKey.Action.MANUAL_REFUND)
        value = parse_amount(amount)
        text = reason.strip()
        if not text:
            raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
        if reason_code not in {c.value for c in RefundCode if c != RefundCode.RETURN}:
            raise ValidationFailed(
                errors={"reason_code": [Msg(gettext_noop("Choose a valid refund reason."))]}
            )
        forbid_own_order(locked, who)
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        if reason_code not in allowed_refund_codes(locked.status, before.paid, before.amount_due):
            raise PaymentRefused(
                Msg(gettext_noop("This refund reason does not fit the order as it is now."))
            )
        _check_refundable(row, value, before.paid)
        if reason_code == RefundCode.CORRECTION and value > before.paid - before.amount_due:
            raise PaymentRefused(
                Msg(gettext_noop("A correction cannot be more than the overpaid part."))
            )
        refund, _credit = book_manual_refund(
            locked,
            row,
            value,
            text=text,
            reason_code=reason_code,
            who=who,
            data={"form_key": str(form_key)},
        )
        return refund


def _check_refundable(row: Payment, value: Decimal, paid: Decimal) -> None:
    _check_row(row, value)
    if value > paid:
        raise PaymentRefused(Msg(gettext_noop("The amount is more than what was paid.")))


def book_manual_refund(
    locked: Order,
    row: Payment,
    value: Decimal,
    *,
    text: str,
    reason_code: str,
    who: Actor,
    credit_reason: str = "refund",
    mail: bool = True,
    data: dict[str, str] | None = None,
) -> tuple[Payment, OrderCredit | None]:
    """The write of a manual refund of a LOCKED order: the refund row, its equal credit, the
    event, the log, `on_ledger_changed` and (with `mail`) the customer mail. It keeps the guards no
    caller may skip (no payment in flight, a non-PayPal payment row with that much left, never
    more than was paid). The caller has checked the actor. `data` adds to the event."""
    if hooks.fire_has_payment_in_flight(locked):
        raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
    before = balance(locked)
    _check_refundable(row, value, before.paid)
    user = who if hasattr(who, "pk") else None
    refund = Payment.objects.create(
        order=locked,
        kind=PaymentKind.REFUND,
        method=row.method,
        amount=value,
        reference=row.reference,
        related_payment=row,
        recorded_by=user,
        initiated_by=user,
        note=text[:300],
    )
    wanted, amount = refund_credit_amounts(locked.total, before.credits, before.balance, value)
    credit = None
    if amount > 0:
        credit = OrderCredit.objects.create(
            order=locked, amount=amount, reason=credit_reason, created_by=user
        )
    if amount < wanted:
        flag_review(locked, "credit_capped", who)
    payload = {"payment_id": refund.pk, **(data or {}), "reason_code": reason_code}
    add_event(locked, "manual_refund", actor=who, reason=text, data=payload)
    log(who, "order.manual_refund", locked, payload)
    hooks.fire_on_ledger_changed(locked)
    if mail:
        queue_customer_mail(
            locked,
            "order_manual_refunded",
            {"number": locked.number, "name": locked.name, "amount": str(quantize_money(value))},
            f"order-{locked.pk}-manual-refunded-{refund.pk}",
        )
    return refund, credit
