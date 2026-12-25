"""The PayPal half of a return refund (plan-012 AC6, D0006).

`orders` plans the refund as parts and books the cash / card / bank ones at once; it never imports
payments. The PayPal parts are sent from here with `refunds.start_refund`, outside any
transaction, and `sync_return_parts` (an `on_ledger_changed` handler) settles a part only from
the refund the verification gate booked. Nothing here writes money.
"""

import logging
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import cast
from uuid import UUID

from django.db import connection, transaction
from django.db.models import CharField, Exists, OuterRef, Q, Value
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Concat
from django.utils.translation import gettext_noop

from apps.orders.emails import portal_return_url
from apps.orders.errors import Msg, OrderError, PaymentRefused
from apps.orders.models import (
    Order,
    OrderEvent,
    ReturnPartKind,
    ReturnPartStatus,
    ReturnRefund,
    ReturnStatus,
)
from apps.orders.paypal_events import PAYPAL_REVIEW_REASON
from apps.orders.services import returns_refund
from apps.orders.services._common import Actor, lock_order

from ..models import RefundAttempt, RefundReason, RefundStatus
from . import alerts, refunds

logger = logging.getLogger(__name__)

LIVE_STATUSES = (RefundStatus.PENDING, RefundStatus.UNKNOWN)
DOUBLE_REFUND = "return_double_refund"
DOUBLE_KEY = "return-double-refund:"  # + attempt id: the `money_risk` key
# The deferred return checks of orders 0012. NOT the stock `returned_qty` check.
_RETURN_CHECKS = (
    "orders_customerreturn_check, orders_returnline_check, "
    "orders_returnrefund_check, orders_returnline_qty"
)


@dataclass(frozen=True)
class ReturnRefundInput:
    """What the owner typed (see `returns_refund.start_return_refund`)."""

    total: Decimal
    shipping: bool
    allocations: Mapping[int, Decimal]  # {payment id: amount}
    expected_paid: Decimal
    expected_goods_value: Decimal
    form_key: UUID
    adjust_reason: str = ""
    note: str = ""  # the text for the PayPal payer


@dataclass(frozen=True)
class ReturnRefundOutcome:
    """How many PayPal parts ended where. All zero: the refund had no PayPal part. `pending`
    includes an attempt with an unknown outcome."""

    completed: int = 0
    pending: int = 0
    failed: int = 0  # PayPal refused it
    not_sent: int = 0  # nothing went to PayPal: Send again or Drop


def _outside_transaction() -> None:
    if connection.in_atomic_block:
        raise RuntimeError("a PayPal refund must not run inside a transaction")


def _send(order: Order, part: ReturnRefund, number: str, note: str, actor: Actor) -> RefundAttempt:
    return refunds.start_refund(
        order,
        cast(int, part.source_payment_id),  # a PayPal part has one (CHECK)
        part.amount,
        RefundReason.RETURN,
        actor=actor,
        note=note or f"NR Gift Shop return {number}",
        return_part_id=part.pk,
    )


def _mark_not_sent(order_id: int, part_id: int) -> ReturnRefund:
    with transaction.atomic():
        return returns_refund.mark_not_sent(lock_order(order_id), part_id)


def refund_return(return_id: int, *, actor: Actor, data: ReturnRefundInput) -> ReturnRefundOutcome:
    """Owner: refund a received return. The plan (with the manual and credit parts) commits
    first, then every PayPal part is sent. Raises what `start_return_refund` raises (nothing was
    written then), and RuntimeError inside a transaction. A part PayPal is never asked about does
    not raise: it is counted `not_sent`."""
    _outside_transaction()
    plan = returns_refund.start_return_refund(
        return_id,
        actor=actor,
        total=data.total,
        shipping=data.shipping,
        adjust_reason=data.adjust_reason,
        allocations=data.allocations,
        note=data.note,
        expected_paid=data.expected_paid,
        expected_goods_value=data.expected_goods_value,
        form_key=data.form_key,
        paypal_left=refunds.refundable,
    )
    order = Order.objects.get(pk=plan.ret.order_id)
    counts: Counter[str] = Counter()
    for part in plan.paypal_parts:
        try:
            attempt = _send(order, part, plan.ret.number, plan.note, actor)
        except OrderError as exc:
            logger.warning("return part %s not sent: %s", part.pk, type(exc).__name__)
            row = _mark_not_sent(order.pk, part.pk)
            counts["not_sent" if row.status == ReturnPartStatus.FAILED else "pending"] += 1
            continue
        if attempt.status in (RefundStatus.COMPLETED, RefundStatus.FAILED):
            counts[attempt.status] += 1
        else:
            counts["pending"] += 1
    return ReturnRefundOutcome(**counts)


def retry_return_part(part_id: int, *, actor: Actor) -> RefundAttempt:
    """Owner: "Send again" for a failed part, or a pending one with no live attempt.

    Raises PermissionDeniedError, PaymentInFlight (already being sent), PaymentRefused (cannot
    be sent; a pending part with nothing sent is then `failed`, so Drop works)."""
    _outside_transaction()
    part = (
        ReturnRefund.objects.select_related("customer_return__order")
        .filter(pk=part_id, kind=ReturnPartKind.PAYPAL)
        .first()
    )
    if part is None:
        raise PaymentRefused(Msg(gettext_noop("This refund part cannot be sent.")))
    ret = part.customer_return
    try:
        return _send(ret.order, part, ret.number, "", actor)
    except PaymentRefused:
        _mark_not_sent(ret.order_id, part.pk)
        raise


# --- the sync ------------------------------------------------------------------------------------
def _has_work(order_id: int) -> bool:
    """One query. False for almost every order: no return in refunding, no PayPal part still
    open, no dropped part PayPal completed after all, and no second completed refund of a part
    that is not flagged yet."""
    done = RefundAttempt.objects.filter(
        return_part_id=OuterRef("pk"), status=RefundStatus.COMPLETED
    )
    flagged = OrderEvent.objects.annotate(risk_key=KeyTextTransform("key", "data")).filter(
        order_id=OuterRef("order_id"),
        type=PAYPAL_REVIEW_REASON,
        risk_key=Concat(
            Value(DOUBLE_KEY), Cast(OuterRef("pk"), CharField()), output_field=CharField()
        ),
    )
    extra = done.exclude(payment_id=OuterRef("refund_payment_id")).filter(~Exists(flagged))
    return ReturnRefund.objects.filter(
        Q(customer_return__status=ReturnStatus.REFUNDING)
        | Q(status__in=returns_refund.OPEN_PARTS)
        | Q(Exists(done), status=ReturnPartStatus.DROPPED)
        | Q(Exists(extra), status=ReturnPartStatus.COMPLETED),
        customer_return__order_id=order_id,
        kind=ReturnPartKind.PAYPAL,
    ).exists()


def sync_return_parts(order: Order) -> None:
    """The `on_ledger_changed` handler (the caller holds the Order lock): move every PayPal part
    of the order to what its refund attempts say. Idempotent. It NEVER raises into the caller
    (the gate's ledger rows must commit): each part runs in its own savepoint, with the deferred
    return checks made immediate so that a violation fails inside it."""
    if not _has_work(order.pk):
        return
    part_ids = list(
        ReturnRefund.objects.filter(customer_return__order_id=order.pk, kind=ReturnPartKind.PAYPAL)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    for part_id in part_ids:
        try:
            with transaction.atomic():
                _set_return_checks("IMMEDIATE")
                _sync_part(lock_order(order.pk), part_id)
                _set_return_checks("DEFERRED")
        except Exception as exc:  # anything: the money is booked, only the return is behind
            logger.warning("return part %s sync failed: %s", part_id, type(exc).__name__)
            _alert_sync_failed(order, part_id)


def _set_return_checks(mode: str) -> None:
    with connection.cursor() as cur:
        cur.execute(f"SET CONSTRAINTS {_RETURN_CHECKS} {mode}")


def _alert_sync_failed(order: Order, part_id: int) -> None:
    try:
        number = ReturnRefund.objects.values_list("customer_return__number", flat=True).get(
            pk=part_id
        )
        alerts.alert(
            f"return-sync:{part_id}",
            "Return refund needs a look",
            f"Return {number} for order {order.number}: the refund could not be matched to the "
            "return. Check the return and PayPal.",
            portal_return_url(number),
        )
    except Exception as exc:
        logger.warning("return part %s alert failed: %s", part_id, type(exc).__name__)


def _sync_part(locked: Order, part_id: int) -> None:
    """Decide from ALL attempts of the part: a completed one settles it (the oldest), else a
    live one keeps it pending, else it failed. A part with no attempt yet is left alone: it is
    about to be sent, or reconcile reports it."""
    part = ReturnRefund.objects.get(pk=part_id)
    attempts = list(RefundAttempt.objects.filter(return_part_id=part_id).order_by("pk"))
    completed = [a for a in attempts if a.status == RefundStatus.COMPLETED]
    if part.status == ReturnPartStatus.COMPLETED:
        extra = [a for a in completed if a.payment_id != part.refund_payment_id]
    elif completed:
        first, extra = completed[0], completed[1:]
        returns_refund.settle_paypal_part(
            locked,
            part_id,
            refund_payment_id=cast(int, first.payment_id),
            credit_id=first.credit_id,
        )
    else:
        extra = []
        if attempts and not any(a.status in LIVE_STATUSES for a in attempts):
            returns_refund.fail_paypal_part(locked, part_id)
    for attempt in extra:  # PayPal paid twice for one part: the gate keeps the row, flag it
        alerts.money_risk(
            locked,
            DOUBLE_REFUND,
            key=f"{DOUBLE_KEY}{attempt.pk}",
            title="Return refunded twice",
            message=(
                f"Order {locked.number}: PayPal completed a second refund of {attempt.amount} "
                "EUR for the same return. Check it with the customer."
            ),
        )
