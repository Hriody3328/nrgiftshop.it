"""What the storefront may show about paying (plan-006 WP6), and what the portal may propose for
a return refund (plan-012). Reads only: nothing here writes.

The purpose rules live in `attempts.expected_amount`; these selectors ask it instead of
repeating them, so the page and the create endpoint can never disagree about what is payable.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import get_language

from apps.orders.models import (
    Channel,
    Order,
    OrderStatus,
    Payment,
    PaymentKind,
    PaymentMethod,
)
from apps.orders.selectors import balance
from apps.orders.services import ledger
from integrations.paypal import is_configured

from .errors import AttemptRefused
from .hooks import has_payment_in_flight
from .models import AttemptPurpose, PaymentAttempt, RefundAttempt, RefundStatus
from .services.attempts import expected_amount
from .services.refunds import refundable

SDK_URL = "https://www.paypal.com/sdk/js"
CURRENCY = "EUR"
LOCALES = {"it": "it_IT", "en": "en_GB"}
# Q3: PayPal + card + Pay Later ("Paga in 3 rate")
FUNDING = "paylater,card"
_BALANCE_STATUSES = (OrderStatus.CONFIRMED, OrderStatus.SHIPPED, OrderStatus.READY_FOR_PICKUP)


@dataclass(frozen=True)
class PaySlot:
    """Buttons to show: which purpose and the amount the server will charge."""

    order_number: str
    purpose: str
    amount: Decimal
    rest: Decimal | None = None  # B: what is left for the delivery


@dataclass(frozen=True)
class PayLink:
    """Tracking page: `due` = a link to the pay page, `open` = a link back to the
    buttons of the done page, `in_progress` = a note."""

    state: str
    amount: Decimal
    order_number: str


def paypal_ready() -> bool:
    """PayPal can take money AND the gate can book it (without our merchant id every capture
    is refused as foreign)."""
    return is_configured() and bool(getattr(settings, "PAYPAL_MERCHANT_ID", ""))


def order_by_number(number: str) -> Order | None:
    """The order with this number, or None. Reads only."""
    return Order.objects.filter(number=number).first()


def order_for_paypal_order(paypal_order_id: str) -> Order | None:
    """The order a PayPal order id (an attempt) belongs to, or None. One query."""
    return Order.objects.filter(
        pk=PaymentAttempt.objects.filter(paypal_order_id=paypal_order_id).values("order_id")[:1]
    ).first()


def _amount_or_none(order: Order, purpose: str) -> Decimal | None:
    try:
        return expected_amount(order, purpose, timezone.now(), creating=True)
    except AttemptRefused:
        return None


def pay_slot(order: Order, request: HttpRequest) -> PaySlot | None:
    """A / B done page: `full` for New A, `deposit` for New B, nothing otherwise (not configured,
    flagged, in flight, terminal, paid, or less than 2 minutes to expiry). Never for a counter
    sale (plan-024): only the phone that opened its QR pays it."""
    if order.channel == Channel.STORE:
        return None
    purpose = {"A": AttemptPurpose.FULL, "B": AttemptPurpose.DEPOSIT}.get(
        order.payment_option or ""
    )
    if purpose is None or not is_configured() or has_payment_in_flight(order):
        return None
    amount = _amount_or_none(order, purpose)
    if amount is None:
        return None
    rest = order.total - amount if purpose == AttemptPurpose.DEPOSIT else None
    return PaySlot(order.number, purpose, amount, rest)


def payment_state(order: Order) -> str:
    """For the done page text when there are no buttons: `in_progress`, `received` or `none`."""
    if has_payment_in_flight(order):
        return "in_progress"
    return "received" if balance(order).paid > 0 else "none"


def pay_link(order: Order, request: HttpRequest) -> PayLink | None:
    """Tracking page: the link while Confirmed / Shipped / Ready with a balance and nothing in
    flight; `open` (back to the buttons of the done page) while a New A / B order waits for its
    first payment; a note while a payment is in flight."""
    b = balance(order)
    if has_payment_in_flight(order):
        if order.status == OrderStatus.NEW or order.status in _BALANCE_STATUSES:
            return PayLink("in_progress", b.balance, order.number)
        return None
    if not is_configured():
        return None
    slot = pay_slot(order, request)
    if slot is not None:
        return PayLink("open", slot.amount, order.number)
    # the same rule the create endpoint applies (review flag, status, balance > 0)
    due = _amount_or_none(order, AttemptPurpose.BALANCE)
    if due is None:
        return None
    return PayLink("due", due, order.number)


def pay_page_context(order: Order, request: HttpRequest) -> dict[str, Any]:
    """The pay page. `state`: pay | in_progress | nothing | unavailable | qr_dead.

    Purpose `balance`, except a counter sale held in New (plan-024): `full`, judged like a
    create (so no buttons in the last 2 minutes, when the create would refuse them)."""
    counter = order.channel == Channel.STORE
    held = counter and order.status == OrderStatus.NEW
    purpose = AttemptPurpose.FULL if held else AttemptPurpose.BALANCE
    base: dict[str, Any] = {
        "order_number": order.number,
        "slot": None,
        "amount": None,
        "counter": counter,
    }
    if has_payment_in_flight(order):
        return {**base, "state": "in_progress"}
    try:
        amount = expected_amount(order, purpose, timezone.now(), creating=held)
    except AttemptRefused as exc:
        if exc.code == "review":
            return {**base, "state": "unavailable"}
        return {**base, "state": "qr_dead" if held else "nothing"}
    if not is_configured():
        return {**base, "state": "unavailable", "amount": amount}
    slot = PaySlot(order.number, purpose, amount)
    return {**base, "state": "pay", "slot": slot, "amount": amount}


def sdk_config(order: Order, language: str | None = None) -> dict[str, str]:
    """Public values for the SDK tag. The client id is public by design; the secret never
    leaves `integrations.paypal`."""
    lang = (language or get_language() or order.language or "it")[:2]
    params = {
        "client-id": settings.PAYPAL_CLIENT_ID,
        "currency": CURRENCY,
        "intent": "capture",
        "components": "buttons",
        "locale": LOCALES.get(lang, LOCALES["it"]),
        "enable-funding": FUNDING,
    }
    return {
        "client_id": settings.PAYPAL_CLIENT_ID,
        "currency": CURRENCY,
        "intent": "capture",
        "locale": params["locale"],
        "funding": FUNDING,
        "src": f"{SDK_URL}?{urlencode(params, safe=',')}",
    }


# --- return refunds (plan-012) -----------------------------------------------------------------
# the order in which `propose` takes the money back
_PROPOSE_ORDER = (
    PaymentMethod.PAYPAL,
    PaymentMethod.BANK_TRANSFER,
    PaymentMethod.CARD_TERMINAL,
    PaymentMethod.CASH,
)


@dataclass(frozen=True)
class ReturnRefundRow:
    """A payment row of the order and what can still be given back from it."""

    payment: Payment
    method: str
    room: Decimal


def return_refund_rows(order_id: int) -> list[ReturnRefundRow]:
    """The payment rows of an order with room left, oldest first. A read without a lock:
    `start_return_refund` checks every allocation again."""
    rows: list[ReturnRefundRow] = []
    for payment in Payment.objects.filter(order_id=order_id, kind=PaymentKind.PAYMENT).order_by(
        "id"
    ):
        if payment.method != PaymentMethod.PAYPAL:
            room = ledger.row_left(payment)  # the rule the ledger and the service apply
        elif payment.paypal_capture_id:
            room = refundable(payment)
        else:
            continue
        if room > 0:
            rows.append(ReturnRefundRow(payment=payment, method=payment.method, room=room))
    return rows


def return_part_states(part_ids: list[int]) -> dict[int, str]:
    """Where the attempts of the return refund parts (of `part_ids`) stand:
    `matching`: PayPal completed one, the part waits for the sync (never send again);
    `sending`: a live attempt;
    `stranded`: only `unknown` attempts with a PayPal refund id, which cannot be released: the
    owner may Drop the part.
    A part NOT in the result has no attempt that counts: a pending one was never sent (a crash
    or an error before the PayPal call). One query; none for an empty list."""
    if not part_ids:
        return {}
    found: dict[int, set[str]] = {}
    rows = (
        RefundAttempt.objects.filter(return_part_id__in=part_ids)
        .exclude(status=RefundStatus.FAILED)
        .values_list("return_part_id", "status", "paypal_refund_id")
    )
    for part_id, status, refund_id in rows:
        if status == RefundStatus.COMPLETED:
            state = "matching"
        elif status == RefundStatus.UNKNOWN and refund_id:
            state = "stranded"
        else:
            state = "sending"
        found.setdefault(part_id, set()).add(state)
    order = ("matching", "sending", "stranded")
    return {pk: min(states, key=order.index) for pk, states in found.items()}


def return_attempt_count(part_id: int) -> int:
    """How many refund attempts a return part has had (failed ones too). One query."""
    return RefundAttempt.objects.filter(return_part_id=part_id).count()


def propose(rows: list[ReturnRefundRow], money: Decimal) -> dict[int, Decimal]:
    """{payment id: amount} for `money`: PayPal (oldest capture first), then bank, card, cash.
    When the rows cannot cover it the sum is lower than `money`."""
    out: dict[int, Decimal] = {}
    left = money
    for row in sorted(rows, key=lambda r: (_PROPOSE_ORDER.index(r.method), r.payment.pk)):
        if left <= 0:
            break
        out[row.payment.pk] = min(row.room, left)
        left -= out[row.payment.pk]
    return out
