"""What the money of one order still needs, in one line (owner 2027-01-01). Display only: the
services check every refund, credit and payment again under the lock."""

from dataclasses import dataclass
from decimal import Decimal

from apps.orders.models import OrderStatus
from apps.orders.tokens import LATE_REFUND_STATUSES
from apps.payments.models import AttemptStatus, RefundReason, RefundStatus

from .selectors import MoneyPanel

ZERO = Decimal("0")
# the customer pays nothing more on these, whatever the ledger says
CLOSED = (OrderStatus.CANCELLING, OrderStatus.DELIVERY_REFUSED, *LATE_REFUND_STATUSES)
RUNNING_PAYMENT = (AttemptStatus.CAPTURING, AttemptStatus.PENDING)
# delivery needs a zero balance: a gap after it is money PayPal took back, not a payment to ask for
AFTER_DELIVERY = (
    OrderStatus.DELIVERED,
    OrderStatus.PARTIALLY_RETURNED,
    OrderStatus.RETURNED,
)
OPEN_REFUND = (RefundStatus.PENDING, RefundStatus.UNKNOWN)


@dataclass(frozen=True)
class NextStep:
    """`kind`: back (all money held goes back), over (paid too much), kept (the deposit of a
    refused delivery stays with the shop), classify, taken (PayPal took money back after the
    delivery), due, wait (only PayPal is still busy), none."""

    kind: str
    amount: Decimal
    refunding: Decimal  # sent to PayPal, not confirmed yet
    unsure: Decimal  # PayPal never said whether it was made
    paying: Decimal  # a PayPal payment being processed
    show_history: bool  # something in the PayPal history needs a look

    @property
    def gives_back(self) -> bool:
        return self.kind in ("back", "over")

    @property
    def busy(self) -> bool:
        """The services refuse every manual row until PayPal is done (`has_payment_in_flight`)."""
        return self.refunding > 0 or self.paying > 0


def _main(
    panel: MoneyPanel, held: Decimal, held_correction: Decimal, paying: Decimal
) -> tuple[str, Decimal]:
    status, bal = panel.order.status, panel.balance
    keeps = status == OrderStatus.DELIVERY_REFUSED and panel.refused_deposit == "keep"
    if status in CLOSED and not keeps and bal.paid - held > 0:
        return "back", bal.paid - held
    if -bal.balance - held_correction > 0:
        return "over", -bal.balance - held_correction
    if panel.unclassified:
        return "classify", ZERO
    if keeps and bal.paid - held > 0:
        return "kept", bal.paid - held
    if status in AFTER_DELIVERY and bal.balance > 0:
        return "taken", bal.balance
    if status not in CLOSED and bal.balance - paying > 0:
        return "due", bal.balance - paying
    return "none", ZERO


def next_step(panel: MoneyPanel) -> NextStep:
    refunds = [a for a in panel.refund_attempts if a.status in OPEN_REFUND]
    held = sum((a.amount for a in refunds), ZERO)
    # as the services count it: only a correction lowers what is overpaid (the others add a credit)
    correction = sum((a.amount for a in refunds if a.reason == RefundReason.CORRECTION), ZERO)
    unsure = sum((a.amount for a in refunds if a.status == RefundStatus.UNKNOWN), ZERO)
    paying = sum((a.amount for a in panel.attempts if a.status in RUNNING_PAYMENT), ZERO)
    kind, amount = _main(panel, held, correction, paying)
    if kind == "none" and (held or paying):
        kind = "wait"
    stuck = any(a.status == AttemptStatus.NEEDS_OWNER for a in panel.attempts)
    return NextStep(
        kind=kind,
        amount=amount,
        refunding=held - unsure,
        unsure=unsure,
        paying=paying,
        show_history=bool(held or paying or stuck or kind == "taken"),
    )


def manual_limits(panel: MoneyPanel, row_left: Decimal) -> dict[str, Decimal]:
    """The most a manual refund of one payment row can be, per reason code the order allows:
    a correction only the overpaid part, the others what is left of the row and of the money."""
    limits = {
        code: min(
            row_left,
            -panel.balance.balance if code == RefundReason.CORRECTION else panel.balance.paid,
        )
        for code in panel.refund_codes
    }
    return {code: limit for code, limit in limits.items() if limit > 0}
