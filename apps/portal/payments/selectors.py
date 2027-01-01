"""Portal reads for the money screens (plan-006 WP7): the review list and one order's money
panel. Nothing here writes; the services own every change."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.core.paginator import Page, Paginator
from django.db.models import QuerySet
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.orders.models import Order, OrderEvent, OrderStatus, Payment, PaymentKind
from apps.orders.paypal_events import PAYPAL_REFUND_CLASSIFIED, PAYPAL_REVIEW_REASON
from apps.orders.selectors import Balance, balance, balances
from apps.orders.services.ledger import allowed_refund_codes
from apps.orders.services.pay_token import pay_token_live
from apps.payments.models import PaymentAttempt, RefundAttempt, RefundReason, RefundStatus
from apps.payments.services.refunds import RefundChoice, refund_choices

REVIEW_PER_PAGE = 20
COLLECTABLE = (OrderStatus.SHIPPED, OrderStatus.READY_FOR_PICKUP)

# Why an order is flagged: the code the services write (`review_reason`), in words for the owner.
REASON_LABELS = {
    "dashboard_refund": gettext_lazy("A refund was made in the PayPal dashboard"),
    "return_refund_amount_differs": gettext_lazy("PayPal refunded another amount for a return"),
    "return_dropped_unconfirmed": gettext_lazy("A dropped return refund may still happen"),
    "dispute": gettext_lazy("PayPal opened a dispute"),
    "paypal_reversal_unverified": gettext_lazy("PayPal reported a reversal we could not verify"),
    "payment_unverified": gettext_lazy("A payment could not be verified with PayPal"),
    "refund_after_failed": gettext_lazy("A refund appeared after a failed one"),
    "late_capture_pending": gettext_lazy("A late PayPal payment is still pending"),
    "payment_pending_long": gettext_lazy("A PayPal payment has been pending too long"),
    "refund_pending_long": gettext_lazy("A PayPal refund has been pending too long"),
    "paypal_mismatch": gettext_lazy("PayPal and our records disagree"),
    "credit_capped": gettext_lazy("A credit was capped at the amount due"),
    "foreign_currency_capture": gettext_lazy("PayPal captured a currency other than EUR"),
    "expired_with_money": gettext_lazy("The order expired while it held money"),
    "expiry_failed": gettext_lazy("The order could not be expired"),
    "store_paid_late": gettext_lazy("PayPal money arrived after the counter sale's time was over"),
    "store_completion_failed": gettext_lazy("A paid counter sale could not be completed"),
    "paypal_invalid_amount": gettext_lazy("A PayPal payment had an amount we cannot book"),
    "paypal_capture_unlocated": gettext_lazy("A PayPal payment could not be matched to an order"),
    "paypal_refund_currency": gettext_lazy("A PayPal refund is not in euro"),
    "paypal_refund_amount": gettext_lazy("A PayPal refund has an amount we cannot book"),
    "paypal_refund_capture_differs": gettext_lazy("A PayPal refund belongs to another payment"),
}
# "paypal_capture_<state>": a capture PayPal reports in a state we do not book (refunded...)
CAPTURE_STATE_PREFIX = "paypal_capture_"
# the part after "paypal_capture: ", "paypal_refund: " and "paypal: "
DETAIL_LABELS = {
    "amount_differs": gettext_lazy("amount differs"),
    "custom_id_differs": gettext_lazy("order reference differs"),
    "attempt_already_paid": gettext_lazy("attempt already paid"),
    "order_not_payable": gettext_lazy("order not payable"),
    "overpaid": gettext_lazy("overpaid"),
    "above_capture": gettext_lazy("more than the capture"),
    "above_paid": gettext_lazy("more than was paid"),
    "cancel_refund_not_cancelling": gettext_lazy("refund while the order is not cancelling"),
    "refund_written_twice": gettext_lazy("refund seen twice"),
    "reversal": gettext_lazy("reversal"),
    "refund_after_failed": gettext_lazy("refund appeared after a failed one"),
    "attempt_needs_owner": gettext_lazy("attempt is waiting for the owner"),
}
PREFIX_LABELS = {
    "paypal_capture": gettext_lazy("PayPal payment does not fit the order"),
    "paypal_refund": gettext_lazy("PayPal refund does not fit the order"),
    "paypal": gettext_lazy("PayPal reversal"),
}


# The model choices are English only (changing them would need a migration), so the portal shows
# these translated labels for the values it displays. Unknown values are shown as stored.
CHOICE_LABELS: dict[str, dict[str, Any]] = {
    "order_status": {
        "new": gettext_lazy("Received"),
        "confirmed": gettext_lazy("Confirmed"),
        "shipped": gettext_lazy("Shipped"),
        "ready_for_pickup": gettext_lazy("Ready for pickup"),
        "delivered": gettext_lazy("Delivered"),
        "rejected": gettext_lazy("Rejected"),
        "expired": gettext_lazy("Expired"),
        "cancelling": gettext_lazy("Cancelling"),
        "cancelled": gettext_lazy("Cancelled"),
        "delivery_refused": gettext_lazy("Delivery refused"),
        "partially_returned": gettext_lazy("Partially returned"),
        "returned": gettext_lazy("Returned"),
    },
    "method": {
        "paypal": gettext_lazy("PayPal"),
        "cash": gettext_lazy("Cash"),
        "card_terminal": gettext_lazy("Card terminal"),
        "bank_transfer": gettext_lazy("Bank transfer"),
    },
    "purpose": {
        "full": gettext_lazy("Paid in full"),
        "deposit": gettext_lazy("Deposit"),
        "balance": gettext_lazy("Balance"),
    },
    "attempt_status": {
        "created": gettext_lazy("Started"),
        "capturing": gettext_lazy("Being captured"),
        "pending": gettext_lazy("Pending"),
        "captured": gettext_lazy("Paid"),
        "declined": gettext_lazy("Declined"),
        "voided": gettext_lazy("Cancelled"),
        "expired": gettext_lazy("Expired"),
        "failed": gettext_lazy("Failed"),
        "needs_owner": gettext_lazy("Needs the owner"),
    },
    "refund_status": {
        "pending": gettext_lazy("Pending"),
        "completed": gettext_lazy("Completed"),
        "failed": gettext_lazy("Failed"),
        "unknown": gettext_lazy("Outcome unknown"),
    },
    "refund_reason": {
        "return": gettext_lazy("Return"),
        "cancel": gettext_lazy("Order cancelled"),
        "refused": gettext_lazy("Delivery refused"),
        "late": gettext_lazy("Payment arrived late"),
        "correction": gettext_lazy("Correction (overpaid)"),
        "dashboard": gettext_lazy("PayPal dashboard"),
    },
}


def choice_label(kind: str, value: str) -> str:
    """The translated label of a stored choice value (see CHOICE_LABELS)."""
    return str(CHOICE_LABELS.get(kind, {}).get(str(value), value))


def reason_text(code: str) -> str:
    """One stored review reason in words. Unknown codes are shown as they are."""
    code = code.strip()
    if code in REASON_LABELS:
        return str(REASON_LABELS[code])
    if code.startswith(CAPTURE_STATE_PREFIX) and code[len(CAPTURE_STATE_PREFIX) :].isidentifier():
        state = code[len(CAPTURE_STATE_PREFIX) :].replace("_", " ")
        return _("A PayPal payment is %(state)s and was not booked") % {"state": state}
    prefix, sep, rest = code.partition(": ")
    if sep and prefix in PREFIX_LABELS:
        details = []
        for item in rest.split(","):
            item = item.strip()
            if item.startswith("attempt_") and item not in DETAIL_LABELS:
                details.append(_("attempt is %(state)s") % {"state": item[len("attempt_") :]})
            else:
                details.append(str(DETAIL_LABELS.get(item, item)))
        return f"{PREFIX_LABELS[prefix]}: {', '.join(details)}"
    return code


def review_reasons(order: Order) -> list[str]:
    """Every reason the order is flagged, first one first: the flag's own reason, then the
    extra reasons recorded since it was raised (`paypal_review_reason` events)."""
    if not order.needs_review:
        return []
    flagged_at = (
        OrderEvent.objects.filter(order_id=order.pk, type="review_flagged")
        .order_by("-at", "-id")
        .values_list("at", flat=True)
        .first()
    )
    extra = OrderEvent.objects.filter(order_id=order.pk, type=PAYPAL_REVIEW_REASON)
    if flagged_at is not None:
        extra = extra.filter(at__gte=flagged_at)
    seen = [order.review_reason]
    for event in extra.order_by("at", "id"):
        text = event.reason or str(event.data.get("reason", ""))
        if text and text not in seen:
            seen.append(text)
    return [reason_text(code) for code in seen if code]


@dataclass(frozen=True)
class ReviewRow:
    order: Order
    balance: Balance
    reason: str


def review_orders() -> QuerySet[Order]:
    """Orders carrying the review flag, newest first (with the account, for the customer's name)."""
    return Order.objects.filter(needs_review=True).select_related("user").order_by("-id")


def review_page(page_number: str | None) -> tuple[Page, list[ReviewRow]]:
    page = Paginator(review_orders(), REVIEW_PER_PAGE).get_page(page_number)
    orders = list(page.object_list)
    by_id = balances(orders)
    rows = [
        ReviewRow(order=o, balance=by_id[o.pk], reason=reason_text(o.review_reason)) for o in orders
    ]
    return page, rows


def collect_state(order: Order) -> str:
    """waiting (QR live) / paid / expired (new QR needed) / closed (order not collectable)."""
    b = balance(order)
    if b.balance <= 0 and b.paid > 0:
        return "paid"
    if order.status not in COLLECTABLE or b.balance <= 0:
        return "closed"
    return "waiting" if pay_token_live(order) else "expired"


def order_by_number(number: str) -> Order | None:
    return Order.objects.filter(number=number).first()


def order_has_refund_attempt(order: Order, attempt_id: int) -> bool:
    return RefundAttempt.objects.filter(pk=attempt_id, order_id=order.pk).exists()


@dataclass(frozen=True)
class LedgerRow:
    payment: Payment
    refund_attempt: RefundAttempt | None
    needs_classifying: bool


@dataclass(frozen=True)
class ManualRow:
    """A non-PayPal payment row that can still be reversed or refunded (R5)."""

    payment: Payment
    row_left: Decimal


@dataclass(frozen=True)
class MoneyPanel:
    order: Order
    balance: Balance
    ledger: list[LedgerRow]
    credits: list[Any]
    attempts: list[PaymentAttempt]
    refund_attempts: list[RefundAttempt]
    unknown_refunds: list[RefundAttempt]
    reasons: list[str]
    choices: list[RefundChoice]
    unclassified: list[LedgerRow]
    fee_total: Decimal
    net_total: Decimal
    manual_rows: list[ManualRow]  # payment rows paid by cash / card terminal / bank, row_left > 0
    refund_codes: tuple[str, ...]  # the manual refund reason codes the order allows now
    can_credit: bool  # a credit needs a balance to lower and a non-New order
    refused_deposit: str  # keep / refund, chosen when the delivery was refused ("" otherwise)


def refused_deposit(order: Order) -> str:
    """What was decided about the money when the delivery was refused: keep or refund."""
    if order.status != OrderStatus.DELIVERY_REFUSED:
        return ""
    event = order.events.filter(to_status=OrderStatus.DELIVERY_REFUSED).order_by("-id").first()
    return str(event.data.get("deposit", "")) if event else ""


def money_panel(order: Order) -> MoneyPanel:
    classified = {
        e.data.get("payment_id")
        for e in OrderEvent.objects.filter(order_id=order.pk, type=PAYPAL_REFUND_CLASSIFIED)
    }
    payments = list(
        Payment.objects.filter(order_id=order.pk).select_related("related_payment").order_by("id")
    )
    by_payment = {
        a.payment_id: a for a in RefundAttempt.objects.filter(payment__in=[p.pk for p in payments])
    }
    ledger: list[LedgerRow] = []
    for p in payments:
        attempt = by_payment.get(p.pk)
        open_dashboard = (
            attempt is not None
            and attempt.reason == RefundReason.DASHBOARD
            and p.kind == PaymentKind.REFUND
            and p.pk not in classified
        )
        ledger.append(LedgerRow(p, attempt, open_dashboard))
    fees = [p.paypal_fee for p in payments if p.kind == PaymentKind.PAYMENT and p.paypal_fee]
    nets = [p.paypal_net for p in payments if p.kind == PaymentKind.PAYMENT and p.paypal_net]
    refund_attempts = list(
        RefundAttempt.objects.filter(order_id=order.pk).select_related("capture").order_by("-id")
    )
    bal = balance(order)
    taken: dict[int, Decimal] = {}
    for p in payments:
        if p.kind in (PaymentKind.REFUND, PaymentKind.REVERSAL) and p.related_payment_id:
            taken[p.related_payment_id] = taken.get(p.related_payment_id, Decimal("0")) + p.amount
    manual_rows = [
        ManualRow(p, p.amount - taken.get(p.pk, Decimal("0")))
        for p in payments
        if p.kind == PaymentKind.PAYMENT
        and p.method != "paypal"
        and p.amount - taken.get(p.pk, Decimal("0")) > 0
    ]
    return MoneyPanel(
        order=order,
        balance=bal,
        ledger=ledger,
        credits=list(order.credits.select_related("created_by").order_by("id")),
        attempts=list(PaymentAttempt.objects.filter(order_id=order.pk).order_by("-id")),
        refund_attempts=refund_attempts,
        unknown_refunds=[a for a in refund_attempts if a.status == RefundStatus.UNKNOWN],
        reasons=review_reasons(order),
        choices=refund_choices(order),
        unclassified=[r for r in ledger if r.needs_classifying],
        fee_total=sum(fees, Decimal("0")),
        net_total=sum(nets, Decimal("0")),
        manual_rows=manual_rows,
        refund_codes=allowed_refund_codes(order.status, bal.paid, bal.amount_due),
        can_credit=order.status != OrderStatus.NEW and bal.balance > 0,
        refused_deposit=refused_deposit(order),
    )
