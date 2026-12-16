"""PayPal ledger writes (plan-006, D0006). The ONLY code that inserts PayPal `Payment` rows.

Only `apps.payments.services.gate` imports this module (import-linter for the other apps, a test
for the rest of `apps.payments`). Every writer is called by the gate with the Order row ALREADY
LOCKED, after the gate checked the PayPal object it re-fetched by id (S2). Each writer:
insert the row (the DB CHECKs decide what a PayPal row may look like) -> `link` callback (the gate
moves its attempt out of the in-flight state, S15) -> `add_event` -> `log` ->
`hooks.fire_on_ledger_changed(order)`. A reversal also fires `on_reversal` (last, profile lock).

plan-006 never confirms an order itself: `on_ledger_changed` runs plan-005's `try_auto_confirm`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import User

from .. import hooks
from ..errors import Msg, PaymentRefused
from ..models import Order, OrderCredit, OrderEvent, Payment, PaymentKind
from ..paypal_events import (
    PAYPAL_PAYMENT,
    PAYPAL_REFUND,
    PAYPAL_REFUND_CLASSIFIED,
    PAYPAL_REINSTATEMENT,
    PAYPAL_REVERSAL,
)
from ..selectors import balance
from ._common import SYSTEM, Actor, add_event, log
from .ledger import refund_credit_amounts
from .review import flag_review

__all__ = [
    "RefundWritten",
    "record_paypal_refund",
    "record_paypal_refund_credit",
    "record_paypal_reinstatement",
    "record_paypal_reversal",
    "record_verified_capture",
]

CREDIT_REASON = "paypal refund"
CLASSIFIED_EVENT = PAYPAL_REFUND_CLASSIFIED

PaymentLink = Callable[[Payment], None]
RefundLink = Callable[[Payment, "OrderCredit | None"], None]


@dataclass(frozen=True)
class RefundWritten:
    payment: Payment
    credit: OrderCredit | None
    capped: bool  # the credit was lower than wanted (the order was flagged `credit_capped`)


def _user(actor: Actor | None) -> User | None:
    return actor if isinstance(actor, User) else None


def _finish(order: Order, *, reversal: bool = False) -> None:
    hooks.fire_on_ledger_changed(order)
    if reversal:
        hooks.fire_on_reversal(order)  # the profile lock (step 7) comes last


def record_verified_capture(
    order: Order,
    *,
    capture_id: str,
    amount: Decimal,
    fee: Decimal | None,
    net: Decimal | None,
    purpose: str = "",
    verified_at: datetime | None = None,
    link: PaymentLink | None = None,
) -> Payment:
    """A PayPal payment the gate verified (our merchant, EUR, COMPLETED, re-fetched by id)."""
    row = Payment.objects.create(
        order=order,
        kind=PaymentKind.PAYMENT,
        method="paypal",
        amount=amount,
        paypal_capture_id=capture_id,
        paypal_fee=fee,
        paypal_net=net,
        verified_at=verified_at or timezone.now(),
    )
    if link is not None:
        link(row)
    add_event(
        order,
        PAYPAL_PAYMENT,
        actor=SYSTEM,
        data={"payment_id": row.pk, "method": "paypal", "purpose": purpose},
    )
    log(SYSTEM, "order.paypal_payment", order, {"payment_id": row.pk, "purpose": purpose})
    _finish(order)
    return row


def _credit_for(
    order: Order, value: Decimal, balance_before: Decimal, credits: Decimal, created_by: User | None
) -> tuple[OrderCredit | None, bool]:
    wanted, credit = refund_credit_amounts(order.total, credits, balance_before, value)
    row = None
    if credit > 0:
        row = OrderCredit.objects.create(
            order=order, amount=credit, reason=CREDIT_REASON, created_by=created_by
        )
    return row, credit < wanted


def record_paypal_refund(
    order: Order,
    *,
    refund_id: str,
    amount: Decimal,
    related_payment: Payment,
    with_credit: bool = True,
    initiated_by: Actor | None = None,
    note: str = "",
    link: RefundLink | None = None,
) -> RefundWritten:
    """A refund PayPal completed. The credit is computed NOW, from the current balance (the
    caller's transaction 2), with plan-005's owner-refund formula; `credit_capped` flags the order
    when the cap bites. `with_credit=False` is the dashboard refund: no credit until the owner
    classifies it (S17)."""
    before = balance(order)
    row = Payment.objects.create(
        order=order,
        kind=PaymentKind.REFUND,
        method="paypal",
        amount=amount,
        related_payment=related_payment,
        paypal_refund_id=refund_id,
        initiated_by=_user(initiated_by),
        note=note[:300],
    )
    credit, capped = (
        _credit_for(order, amount, before.balance, before.credits, _user(initiated_by))
        if with_credit
        else (None, False)
    )
    if link is not None:
        link(row, credit)
    add_event(
        order,
        PAYPAL_REFUND,
        actor=initiated_by or SYSTEM,
        data={
            "payment_id": row.pk,
            "credit": str(credit.amount) if credit else "0",
            "capped": capped,
        },
    )
    log(
        initiated_by or SYSTEM,
        "order.paypal_refund",
        order,
        {"payment_id": row.pk, "credited": credit is not None},
    )
    if capped:
        flag_review(order, "credit_capped", initiated_by or SYSTEM)
    _finish(order)
    return RefundWritten(payment=row, credit=credit, capped=capped)


def record_paypal_refund_credit(
    order: Order, *, refund_payment: Payment, actor: Actor, reason: str
) -> OrderCredit | None:
    """Classify a dashboard refund: add the credit for an EXISTING PayPal refund row, with the
    same formula. Allowed on a New order because it is tied to a refund row. Once per row."""
    if (
        refund_payment.order_id != order.pk
        or refund_payment.kind != PaymentKind.REFUND
        or refund_payment.method != "paypal"
    ):
        raise PaymentRefused(Msg(gettext_noop("Only a PayPal refund row can be classified.")))
    if OrderEvent.objects.filter(
        order_id=order.pk, type=CLASSIFIED_EVENT, data__payment_id=refund_payment.pk
    ).exists():
        raise PaymentRefused(Msg(gettext_noop("This refund was already classified.")))
    now = balance(order)
    # `now` already counts the refund row; the balance before it was lower by its amount.
    credit, capped = _credit_for(
        order,
        refund_payment.amount,
        now.balance - refund_payment.amount,
        now.credits,
        _user(actor),
    )
    add_event(
        order,
        CLASSIFIED_EVENT,
        actor=actor,
        reason=reason,
        data={"payment_id": refund_payment.pk, "credit": str(credit.amount) if credit else "0"},
    )
    log(actor, "order.paypal_refund_classified", order, {"payment_id": refund_payment.pk})
    if capped:
        flag_review(order, "credit_capped", actor)
    _finish(order)
    return credit


def record_paypal_reversal(
    order: Order,
    *,
    resource_id: str,
    amount: Decimal,
    related_payment: Payment,
    link: PaymentLink | None = None,
) -> Payment:
    """A chargeback / reversal PayPal made. The row carries the PayPal resource id as
    `paypal_refund_id` and `paypal_event_key = "reversal:<id>"`, so one resource is written once
    (A12). The gate flagged the order BEFORE this insert."""
    row = Payment.objects.create(
        order=order,
        kind=PaymentKind.REVERSAL,
        method="paypal",
        amount=amount,
        related_payment=related_payment,
        paypal_refund_id=resource_id,
        paypal_event_key=f"reversal:{resource_id}",
    )
    if link is not None:
        link(row)
    add_event(order, PAYPAL_REVERSAL, actor=SYSTEM, data={"payment_id": row.pk})
    log(SYSTEM, "order.paypal_reversal", order, {"payment_id": row.pk})
    _finish(order, reversal=True)
    return row


def record_paypal_reinstatement(
    order: Order, *, resource_id: str, amount: Decimal, related_payment: Payment
) -> Payment:
    """PayPal gave a reversed amount back (R7). Exists but is NOT wired yet: the resource shape
    is unconfirmed. `related_payment` is the reversal row."""
    row = Payment.objects.create(
        order=order,
        kind=PaymentKind.REINSTATEMENT,
        method="paypal",
        amount=amount,
        related_payment=related_payment,
        paypal_event_key=f"reinstatement:{resource_id}",
    )
    add_event(order, PAYPAL_REINSTATEMENT, actor=SYSTEM, data={"payment_id": row.pk})
    log(SYSTEM, "order.paypal_reinstatement", order, {"payment_id": row.pk})
    _finish(order)
    return row
