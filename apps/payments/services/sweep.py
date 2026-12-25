"""The daily sweep (plan-006 A1): catch what webhooks and reconcile missed.

For every PayPal capture on an order that is not final, or Delivered / (Partially) returned within
the last 180 days, GET the capture. When PayPal shows it `REFUNDED` / `PARTIALLY_REFUNDED` /
`REVERSED` beyond what our ledger holds for it, the order is flagged `paypal_mismatch` and the
owners are alerted. The sweep NEVER writes money: webhooks, reconcile and the owner do.

No new column: the cursor is `PaymentAttempt.last_checked_at` of the CAPTURED attempt that made
the capture (reconcile never touches a captured attempt). Each run takes the least recently
checked first, so a run that stops at its budget continues where it stopped the next day.
"""

import logging
import time
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Sum
from django.utils import timezone

from apps.orders.models import OrderEvent, OrderStatus, Payment, PaymentKind
from apps.orders.services._common import lock_order
from integrations.paypal import PayPalCapture, PayPalError, get_paypal_client
from integrations.paypal.protocol import InvalidAmount, parse_amount

from ..models import AttemptStatus, PaymentAttempt, RefundAttempt, RefundStatus
from . import alerts

logger = logging.getLogger(__name__)

RECENT = timedelta(days=180)
NOT_FINAL = (
    OrderStatus.NEW,
    OrderStatus.CONFIRMED,
    OrderStatus.SHIPPED,
    OrderStatus.READY_FOR_PICKUP,
    OrderStatus.CANCELLING,
)
DELIVERED_STATES = (
    OrderStatus.DELIVERED,
    OrderStatus.PARTIALLY_RETURNED,
    OrderStatus.RETURNED,
)
ZERO = Decimal("0")
MISMATCH_FLAG = "paypal_mismatch"


def _sum(qs) -> Decimal:  # type: ignore[no-untyped-def]
    return qs.aggregate(s=Sum("amount"))["s"] or ZERO


def _candidates(limit: int) -> list[int]:
    since = timezone.now() - RECENT
    delivered_lately = Exists(
        OrderEvent.objects.filter(
            order_id=OuterRef("order_id"), to_status__in=DELIVERED_STATES, at__gte=since
        )
    )
    return list(
        PaymentAttempt.objects.filter(
            status=AttemptStatus.CAPTURED,
            payment__kind=PaymentKind.PAYMENT,
            payment__method="paypal",
        )
        .filter(
            Q(order__status__in=NOT_FINAL)
            | (Q(order__status__in=DELIVERED_STATES) & delivered_lately)
        )
        .order_by(F("last_checked_at").asc(nulls_first=True), "id")
        .values_list("pk", flat=True)[:limit]
    )


def _refunded_total(capture: PayPalCapture) -> Decimal | None:
    """PayPal's own running total, when the capture carries it (`total_refunded_amount`)."""
    breakdown = capture.raw.get("seller_receivable_breakdown")
    amount = breakdown.get("total_refunded_amount") if isinstance(breakdown, dict) else None
    try:
        return parse_amount(amount.get("value")) if isinstance(amount, dict) else None
    except InvalidAmount:
        return None


def _mismatch(payment: Payment, capture: PayPalCapture) -> bool:
    """Does PayPal show more taken from this capture than the ledger (plus refunds still
    in flight, which reconcile is about to record) holds?"""
    rows = Payment.objects.filter(related_payment_id=payment.pk)
    refunds = _sum(rows.filter(kind=PaymentKind.REFUND))
    reversals = _sum(rows.filter(kind=PaymentKind.REVERSAL))
    held = _sum(RefundAttempt.objects.filter(capture_id=payment.pk, status=RefundStatus.PENDING))
    taken = refunds + reversals + held
    status = capture.status
    if status == "REFUNDED":
        return taken < payment.amount
    if status == "PARTIALLY_REFUNDED":
        total = _refunded_total(capture)
        return taken < total if total is not None else taken <= 0
    if status == "REVERSED":
        return reversals <= 0 and taken < payment.amount
    return False


def _check(attempt_id: int, stats: dict[str, int]) -> None:
    attempt = PaymentAttempt.objects.select_related("payment").get(pk=attempt_id)
    payment = attempt.payment
    if payment is None or not payment.paypal_capture_id:
        return
    capture = get_paypal_client().get_capture(payment.paypal_capture_id)
    PaymentAttempt.objects.filter(pk=attempt_id).update(
        last_checked_at=timezone.now(), last_paypal_status=capture.status[:30]
    )
    stats["checked"] += 1
    if not _mismatch(payment, capture):
        return
    with transaction.atomic():
        order = lock_order(payment.order_id)
        alerts.money_risk(  # recorded even on an order already flagged for another reason
            order,
            MISMATCH_FLAG,
            key=f"paypal-mismatch-{payment.pk}-{capture.status}",
            title="PayPal and the ledger disagree",
            message=(
                f"Order {order.number}: PayPal shows a payment as {capture.status} but our "
                "ledger does not hold that refund or reversal. Nothing was changed; check PayPal."
            ),
        )
    stats["mismatches"] += 1


def run_sweep(*, budget_seconds: int = 60, limit: int = 200) -> dict[str, int]:
    """Check up to `limit` captures within `budget_seconds`, least recently checked first."""
    deadline = time.monotonic() + budget_seconds
    stats = {"checked": 0, "mismatches": 0, "errors": 0}
    for attempt_id in _candidates(limit):
        if time.monotonic() >= deadline:
            break
        try:
            _check(attempt_id, stats)
        except PayPalError as exc:
            stats["errors"] += 1
            logger.warning("sweep attempt#%s: %s", attempt_id, type(exc).__name__)
        except Exception:
            stats["errors"] += 1
            logger.exception("sweep attempt#%s failed", attempt_id)
    return stats
