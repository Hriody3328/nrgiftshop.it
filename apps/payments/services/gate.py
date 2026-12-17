"""The PayPal verification gate (D0006, S2-S4, S15-S18). The ONLY module that imports
`apps.orders.services.ledger_paypal` (a test enforces it).

Every input is an object OUR server fetched from PayPal by id (`get_capture`, `get_refund`):
never a browser value, a webhook payload or the capture-call response body. Each entry point
locks the Order row FIRST (then its attempts), works in one transaction, and makes no HTTP call.

Order of events for money that PayPal really captured, so it is never lost (A2, A4):
foreign merchant / foreign currency / orphan -> no row, alert; our merchant + EUR + COMPLETED ->
business fit; any misfit -> `money_risk` BEFORE the insert (flag, timeline event and owner alert;
the flag means `try_auto_confirm` can never confirm it), then the row is written anyway.
"""

import logging
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils.translation import gettext_noop

from apps.orders.emails import portal_order_url
from apps.orders.errors import Msg, PaymentRefused, ValidationFailed
from apps.orders.models import Order, OrderCredit, OrderStatus, Payment, PaymentKind
from apps.orders.selectors import balance
from apps.orders.services import ledger_paypal
from apps.orders.services._common import Actor, forbid_own_order, fresh_actor, lock_order
from integrations.paypal import PayPalCapture, PayPalRefund
from integrations.paypal.protocol import valid_id

from ..hooks import release_attempt, release_refund_attempt
from ..models import (
    OPEN_ATTEMPT_STATUSES,
    AttemptPurpose,
    AttemptStatus,
    PaymentAttempt,
    RefundAttempt,
    RefundReason,
    RefundStatus,
)
from . import alerts

logger = logging.getLogger(__name__)

PAYABLE = (OrderStatus.CONFIRMED, OrderStatus.SHIPPED, OrderStatus.READY_FOR_PICKUP)
INVALID_ATTEMPT = (
    AttemptStatus.VOIDED,
    AttemptStatus.EXPIRED,
    AttemptStatus.DECLINED,
    AttemptStatus.FAILED,
    AttemptStatus.NEEDS_OWNER,
)
DECLINED_STATUSES = ("DECLINED", "FAILED", "DENIED")
CENT = Decimal("0.01")
EUR = "EUR"
FLAG_DASHBOARD = "dashboard_refund"


class Verdict(StrEnum):
    RECORDED = "recorded"  # a ledger row was written (it may also have flagged the order)
    DUPLICATE = "duplicate"  # already recorded: idempotent no-op
    PENDING = "pending"  # PayPal has not settled it (no row)
    DECLINED = "declined"  # PayPal declined it (no row)
    FAILED = "failed"  # a refund PayPal failed (no row)
    FOREIGN_MERCHANT = "foreign_merchant"  # not our money (no row, alert)
    FOREIGN_CURRENCY = "foreign_currency"  # not EUR (no row, order flagged, alert)
    ORPHAN = "orphan"  # no attempt matches (no row, alert)
    INVALID = "invalid"  # an amount we cannot book (no row, alert)
    NEEDS_OWNER = "needs_owner"  # a state we do not book (no row, flag, alert)
    MISMATCH = "mismatch"  # a refund that does not match its capture (no row, flag, alert)


@dataclass(frozen=True)
class Outcome:
    verdict: Verdict
    payment: Payment | None = None
    order_id: int | None = None
    attempt_id: int | None = None
    flagged: str = ""  # the review reason THIS call set on the order ("" when it set nothing)
    risk: str = ""  # the money-risk reason this call raised (timeline + alert), flagged or not
    reason: str = ""

    @property
    def recorded(self) -> bool:
        return self.verdict == Verdict.RECORDED


# --- small helpers -----------------------------------------------------------------------------
def _two_decimals(amount: Decimal) -> bool:
    return amount.is_finite() and amount > 0 and amount == amount.quantize(CENT)


def _locked_attempt(pk: int) -> PaymentAttempt:
    return PaymentAttempt.objects.select_for_update().get(pk=pk)


def _located_attempt(capture: PayPalCapture) -> tuple[int, int] | None:
    """(attempt id, order id) by the PayPal order id of the re-fetched capture (S3)."""
    if capture.paypal_order_id:
        row = (
            PaymentAttempt.objects.filter(paypal_order_id=capture.paypal_order_id)
            .values_list("pk", "order_id")
            .first()
        )
        return (row[0], row[1]) if row else None
    return None


def _hint_located(hint: PaymentAttempt | None) -> tuple[int, int] | None:
    return (hint.pk, hint.order_id) if hint is not None else None


def _capture_taken(capture_payment: Payment) -> Decimal:
    """What refund and reversal rows already take from this capture."""
    return Payment.objects.filter(
        related_payment=capture_payment, kind__in=[PaymentKind.REFUND, PaymentKind.REVERSAL]
    ).aggregate(s=Sum("amount"))["s"] or Decimal("0")


def _risk(
    order: Order, reasons: list[str], prefix: str, *, key: str, title: str, message: str
) -> tuple[str, str]:
    """Flag BEFORE any insert (A4), and always leave a timeline event and an owner alert, even
    when the order was already flagged for another reason. Returns (the reason we raised, the
    reason this call really set on the order: "" when the order was flagged already)."""
    text = f"{prefix}: {', '.join(reasons)}"
    newly = alerts.money_risk(order, text, key=key, title=title, message=message)
    order.refresh_from_db()
    return text, (text if newly else "")


def _payable_for(order: Order, purpose: str) -> bool:
    if purpose == AttemptPurpose.BALANCE:
        return order.status in PAYABLE
    option = "A" if purpose == AttemptPurpose.FULL else "B"
    return order.status == OrderStatus.NEW and order.payment_option == option


# --- capture (S3, S4) --------------------------------------------------------------------------
def record_capture(capture: PayPalCapture, *, attempt: PaymentAttempt | None = None) -> Outcome:
    """Decide what a capture re-fetched by id means for the ledger. Never raises for a business
    problem: every case is an `Outcome` the caller turns into a response / status.

    `attempt` is only a hint for the cases where no order is known from the capture itself (it
    lets a foreign / pending / declined capture close the attempt it came from)."""
    merchant = getattr(settings, "PAYPAL_MERCHANT_ID", "")
    if not merchant or capture.payee_merchant_id != merchant:
        return _foreign_merchant(capture, attempt)
    existing = Payment.objects.filter(
        kind=PaymentKind.PAYMENT, paypal_capture_id=capture.id
    ).first()
    if existing is not None:  # already in the ledger: whatever PayPal says now (refunded...)
        return Outcome(Verdict.DUPLICATE, payment=existing, order_id=existing.order_id)
    if not _two_decimals(capture.amount):
        return _invalid_amount(capture, attempt)
    if capture.status != "COMPLETED":
        return _not_completed(capture, attempt)
    if capture.currency != EUR:
        return _foreign_currency(capture, attempt)
    return _record_completed(capture, attempt)


Risk = tuple[str, str, str]  # alert key, title, message


def _fail_attempt(
    located: tuple[int, int] | None,
    status: str,
    reason: str,
    capture_id: str,
    flag: str = "",
    risk: Risk | None = None,
) -> int | None:
    """Close an in-flight / open attempt (Order lock first), optionally flagging its order
    (`flag` + `risk` = the alert that goes with it)."""
    if located is None:
        return None
    attempt_id, order_id = located
    with transaction.atomic():
        order = lock_order(order_id)
        attempt = _locked_attempt(attempt_id)
        if flag and risk is not None:
            alerts.money_risk(order, flag, key=risk[0], title=risk[1], message=risk[2])
        if attempt.status in OPEN_ATTEMPT_STATUSES:
            release_attempt(attempt, status, reason, paypal_capture_id=capture_id)
    return order_id


def _note_status(located: tuple[int, int] | None, status: str, capture_id: str) -> bool:
    """A CLOSED attempt (no money) learns what PayPal says about its capture now, so the final
    check knows when the capture has settled. True when this changed the stored status."""
    if located is None:
        return False
    with transaction.atomic():
        lock_order(located[1])
        attempt = _locked_attempt(located[0])
        if (
            attempt.status in OPEN_ATTEMPT_STATUSES
            or attempt.payment_id is not None
            or attempt.last_paypal_status == status
        ):
            return False
        attempt.last_paypal_status = status
        attempt.paypal_capture_id = attempt.paypal_capture_id or capture_id
        attempt.save(update_fields=["last_paypal_status", "paypal_capture_id"])
    return True


def _foreign_merchant(capture: PayPalCapture, hint: PaymentAttempt | None) -> Outcome:
    located = _located_attempt(capture) or _hint_located(hint)
    order_id = _fail_attempt(located, AttemptStatus.FAILED, "foreign_merchant", capture.id)
    alerts.alert(
        f"paypal-foreign-{capture.id}",
        "PayPal capture for another merchant",
        f"Capture {capture.id} was not made to our merchant account. Nothing was recorded.",
    )
    logger.warning("capture %s: foreign merchant", capture.id)
    return Outcome(
        Verdict.FOREIGN_MERCHANT,
        order_id=order_id,
        attempt_id=located[0] if located else None,
        reason="foreign_merchant",
    )


def _invalid_amount(capture: PayPalCapture, hint: PaymentAttempt | None) -> Outcome:
    located = _located_attempt(capture) or _hint_located(hint)
    risk = (
        f"paypal-badamount-{capture.id}",
        "PayPal capture with an unusable amount",
        f"Capture {capture.id} has an amount we cannot book. Nothing was recorded.",
    )
    order_id = _fail_attempt(
        located, AttemptStatus.NEEDS_OWNER, "invalid_amount", capture.id,
        "paypal_invalid_amount", risk,
    )  # fmt: skip
    alerts.alert(*risk)  # no order known: still tell the owners (once per key)
    return Outcome(Verdict.INVALID, order_id=order_id, reason="invalid_amount")


def _not_completed(capture: PayPalCapture, hint: PaymentAttempt | None) -> Outcome:
    """Our merchant, not COMPLETED: no row. PENDING keeps the attempt in flight; DECLINED closes
    it (and re-fires the hook); anything else (REFUNDED...) goes to the owner."""
    located = _located_attempt(capture) or _hint_located(hint)
    order_id = located[1] if located else None
    attempt_id = located[0] if located else None
    status = capture.status
    if status == "PENDING":
        if located is not None:
            _pending_capture(located, capture)
        return Outcome(Verdict.PENDING, order_id=order_id, attempt_id=attempt_id)
    if status in DECLINED_STATUSES:
        _fail_attempt(located, AttemptStatus.DECLINED, "capture_declined", capture.id)
        _note_status(located, status, capture.id)
        return Outcome(Verdict.DECLINED, order_id=order_id, attempt_id=attempt_id)
    risk = (
        f"paypal-state-{capture.id}-{status}",
        "PayPal capture in a state we do not book",
        f"Capture {capture.id} is {status} and not in the ledger. Check it in PayPal.",
    )
    _fail_attempt(
        located, AttemptStatus.NEEDS_OWNER, f"capture_{status.lower()}"[:100], capture.id,
        f"paypal_capture_{status.lower()}", risk,
    )  # fmt: skip
    _note_status(located, status, capture.id)
    alerts.alert(*risk)
    return Outcome(Verdict.NEEDS_OWNER, order_id=order_id, attempt_id=attempt_id, reason=status)


def _pending_capture(located: tuple[int, int], capture: PayPalCapture) -> None:
    """PENDING: an open attempt becomes `pending`; a CLOSED attempt whose capture is still
    PENDING is a late capture we cannot book yet: flag it once and let the final check keep
    watching it until it settles."""
    with transaction.atomic():
        order = lock_order(located[1])
        attempt = _locked_attempt(located[0])
        if attempt.status in (AttemptStatus.CREATED, AttemptStatus.CAPTURING):
            attempt.status = AttemptStatus.PENDING
            attempt.paypal_capture_id = capture.id
            attempt.last_paypal_status = capture.status
            attempt.save(update_fields=["status", "paypal_capture_id", "last_paypal_status"])
        elif (
            attempt.status not in OPEN_ATTEMPT_STATUSES
            and attempt.payment_id is None
            and attempt.last_paypal_status != capture.status
        ):
            attempt.last_paypal_status = capture.status
            attempt.paypal_capture_id = attempt.paypal_capture_id or capture.id
            attempt.save(update_fields=["last_paypal_status", "paypal_capture_id"])
            alerts.money_risk(
                order,
                "late_capture_pending",
                key=f"paypal-late-pending-{capture.id}",
                title="PayPal capture pending after the attempt closed",
                message=(
                    f"Order {order.number}: capture {capture.id} is PENDING at PayPal but its "
                    "attempt is closed. It is watched until it settles; do not deliver yet."
                ),
            )


def _foreign_currency(capture: PayPalCapture, hint: PaymentAttempt | None) -> Outcome:
    """COMPLETED but not EUR: the ledger is EUR-only, so no row; the order is flagged (which also
    stops expiry) and the attempt goes to the owner."""
    located = _located_attempt(capture) or _hint_located(hint)
    risk = (
        f"paypal-currency-{capture.id}",
        "PayPal capture in a foreign currency",
        f"Capture {capture.id} ({capture.amount} {capture.currency}) is not EUR. "
        "Nothing was recorded; refund or handle it in PayPal.",
    )
    order_id = _fail_attempt(
        located,
        AttemptStatus.NEEDS_OWNER,
        "foreign_currency",
        capture.id,
        "foreign_currency_capture",
        risk,
    )
    alerts.alert(*risk)
    return Outcome(
        Verdict.FOREIGN_CURRENCY,
        order_id=order_id,
        attempt_id=located[0] if located else None,
        flagged="foreign_currency_capture" if order_id else "",
        reason="foreign_currency",
    )


def _orphan(capture: PayPalCapture, hint: PaymentAttempt | None = None) -> Outcome:
    """No attempt matches the capture's PayPal order id. When PayPal gave NO order id at all
    (PAYPAL-ASSUMPTION: GET capture carries `supplementary_data.related_ids.order_id`) the hint
    attempt, if any, must not stay in flight forever: it goes to the owner and its order is
    flagged. The capture is still not booked: only an order id PayPal gave locates money (S3)."""
    risk = (
        f"paypal-orphan-{capture.id}",
        "PayPal capture without an order",
        f"Capture {capture.id} ({capture.amount} {capture.currency}) matches no payment attempt. "
        "Nothing was recorded; find it in PayPal.",
    )
    located = _hint_located(hint) if capture.paypal_order_id is None else None
    order_id = _fail_attempt(
        located, AttemptStatus.NEEDS_OWNER, "capture_without_order_id", capture.id,
        "paypal_capture_unlocated", risk,
    )  # fmt: skip
    alerts.alert(*risk)
    logger.warning("capture %s: orphan", capture.id)
    return Outcome(
        Verdict.ORPHAN,
        order_id=order_id,
        attempt_id=located[0] if located else None,
        flagged="paypal_capture_unlocated" if located else "",
        reason="orphan",
    )


def _misfit(order: Order, attempt: PaymentAttempt, capture: PayPalCapture) -> list[str]:
    """S4 business fit, read under the Order lock BEFORE the insert."""
    reasons: list[str] = []
    if capture.amount != attempt.amount:
        reasons.append("amount_differs")
    if capture.custom_id != str(attempt.public_id):
        reasons.append("custom_id_differs")
    if attempt.status in INVALID_ATTEMPT:  # status when found, never wall clock (A18)
        reasons.append(f"attempt_{attempt.status}")
    elif attempt.status == AttemptStatus.CAPTURED or attempt.payment_id is not None:
        reasons.append("attempt_already_paid")
    if not _payable_for(order, attempt.purpose):
        reasons.append("order_not_payable")
    if balance(order).balance - capture.amount < 0:
        reasons.append("overpaid")
    return reasons


def _record_completed(capture: PayPalCapture, hint: PaymentAttempt | None = None) -> Outcome:
    located = _located_attempt(capture)
    if located is None:
        existing = Payment.objects.filter(
            kind=PaymentKind.PAYMENT, paypal_capture_id=capture.id
        ).first()
        if existing is not None:
            return Outcome(Verdict.DUPLICATE, payment=existing, order_id=existing.order_id)
        return _orphan(capture, hint)
    attempt_id, order_id = located
    with transaction.atomic():
        order = lock_order(order_id)
        attempt = _locked_attempt(attempt_id)
        existing = Payment.objects.filter(
            kind=PaymentKind.PAYMENT, paypal_capture_id=capture.id
        ).first()
        if existing is not None:
            return Outcome(
                Verdict.DUPLICATE, payment=existing, order_id=order_id, attempt_id=attempt_id
            )
        reasons = _misfit(order, attempt, capture)
        risk, flagged = "", ""
        if reasons:
            risk, flagged = _risk(
                order,
                reasons,
                "paypal_capture",
                key=f"paypal-risk-{capture.id}",
                title="PayPal capture needs a look",
                message=(
                    f"Order {order.number}: capture {capture.id} was recorded but does not fit "
                    f"the order ({', '.join(reasons)}). Check it before shipping."
                ),
            )
        purpose = attempt.purpose

        def link(payment: Payment) -> None:
            """Save the attempt as captured BEFORE the hook fires (S15): the CHECK wants the
            payment row first, so the writer calls this between the insert and the hook."""
            if attempt.payment_id is None:
                attempt.status = AttemptStatus.CAPTURED
                attempt.status_reason = ", ".join(reasons)[:100]  # the real misfit, "" when none
                attempt.payment = payment
                attempt.paypal_capture_id = capture.id
                attempt.last_paypal_status = capture.status
                attempt.finished_at = payment.created_at
                attempt.save(
                    update_fields=[
                        "status",
                        "status_reason",
                        "payment",
                        "paypal_capture_id",
                        "last_paypal_status",
                        "finished_at",
                    ]
                )

        payment = ledger_paypal.record_verified_capture(
            order,
            capture_id=capture.id,
            amount=capture.amount,
            fee=capture.fee,
            net=capture.net,
            purpose=purpose,
            link=link,
        )
    return Outcome(
        Verdict.RECORDED,
        payment=payment,
        order_id=order_id,
        attempt_id=attempt_id,
        flagged=flagged,
        risk=risk,
    )


# --- refunds (S16, S17) ------------------------------------------------------------------------
def _refund_misfit(
    order: Order, capture_payment: Payment, refund: PayPalRefund, *, reason: str = ""
) -> list[str]:
    reasons: list[str] = []
    if _capture_taken(capture_payment) + refund.amount > capture_payment.amount:
        reasons.append("above_capture")  # written AND flagged (S16, A12)
    if refund.amount > balance(order).paid:
        reasons.append("above_paid")
    if reason == RefundReason.CANCEL and order.status != OrderStatus.CANCELLING:
        reasons.append("cancel_refund_not_cancelling")  # A10
    return reasons


def _refund_mismatch(capture_payment: Payment, refund: PayPalRefund) -> str:
    if refund.currency != EUR:
        return "refund_currency"
    if not _two_decimals(refund.amount):
        return "refund_amount"
    if refund.capture_id is not None and refund.capture_id != capture_payment.paypal_capture_id:
        return "refund_capture_differs"
    return ""


def _close_written_twice(att: RefundAttempt, existing: Payment, refund_id: str) -> None:
    """The refund row exists already (written another way): take the portal attempt out of
    flight without a second row. Completed when that row is this attempt's refund, else failed."""
    mine = (
        existing.kind == PaymentKind.REFUND
        and existing.related_payment_id == att.capture_id
        and not RefundAttempt.objects.filter(payment=existing).exclude(pk=att.pk).exists()
        and not RefundAttempt.objects.filter(paypal_refund_id=refund_id).exclude(pk=att.pk).exists()
    )
    if not mine:
        release_refund_attempt(att, RefundStatus.FAILED, "refund_written_twice")
        return
    att.paypal_refund_id = refund_id
    att.payment = existing
    att.save(update_fields=["paypal_refund_id", "payment"])
    release_refund_attempt(att, RefundStatus.COMPLETED, "")


def record_refund(refund_attempt: RefundAttempt | int, refund: PayPalRefund) -> Outcome:
    """Finish a portal refund from the refund PayPal returned (re-fetched by id).

    COMPLETED -> status `completed` is saved with the row, the credit is computed from the
    CURRENT balance (this is transaction 2) and written with it; PENDING -> stays pending;
    FAILED / CANCELLED -> `failed` + the hook fires again (a waiting cancel proceeds).

    A COMPLETED refund is ALWAYS booked, even when our attempt was already `failed` / `unknown`
    (PayPal did refund after our side gave up): the order is then flagged `refund_after_failed`
    and the owners are alerted, because the money really left."""
    pk = refund_attempt if isinstance(refund_attempt, int) else refund_attempt.pk
    order_id = RefundAttempt.objects.values_list("order_id", flat=True).get(pk=pk)
    with transaction.atomic():
        order = lock_order(order_id)
        att = RefundAttempt.objects.select_for_update().select_related("capture").get(pk=pk)
        if att.status == RefundStatus.COMPLETED:
            return Outcome(Verdict.DUPLICATE, payment=att.payment, order_id=order_id)
        late = att.status in (RefundStatus.FAILED, RefundStatus.UNKNOWN)
        if att.status == RefundStatus.FAILED and refund.status != "COMPLETED":
            return Outcome(Verdict.FAILED, order_id=order_id, reason="already_failed")
        mismatch = _refund_mismatch(att.capture, refund)
        if mismatch:
            alerts.money_risk(
                order,
                f"paypal_{mismatch}",
                key=f"paypal-refund-mismatch-{refund.id}",
                title="PayPal refund does not match",
                message=f"Order {order.number}: refund {refund.id} does not match its capture.",
            )
            if att.status == RefundStatus.PENDING:
                release_refund_attempt(att, RefundStatus.UNKNOWN, mismatch)
            return Outcome(Verdict.MISMATCH, order_id=order_id, reason=mismatch)
        existing = Payment.objects.filter(paypal_refund_id=refund.id).first()
        if existing is not None:  # the same refund was written another way: no second row
            risk, flagged = _risk(
                order,
                ["refund_written_twice"],
                "paypal_refund",
                key=f"paypal-risk-{refund.id}",
                title="PayPal refund needs a look",
                message=f"Order {order.number}: refund {refund.id} was already in the ledger.",
            )
            if att.status in (RefundStatus.PENDING, RefundStatus.UNKNOWN):
                _close_written_twice(att, existing, refund.id)
            return Outcome(
                Verdict.DUPLICATE, payment=existing, order_id=order_id, flagged=flagged, risk=risk
            )
        if refund.status == "PENDING":
            fields = []
            if att.paypal_refund_id is None:
                att.paypal_refund_id = refund.id
                fields.append("paypal_refund_id")
            if att.status == RefundStatus.UNKNOWN:  # PayPal is still processing it: watch it again
                att.status = RefundStatus.PENDING
                att.finished_at = None
                att.error_text = ""
                fields += ["status", "finished_at", "error_text"]
            if fields:
                att.save(update_fields=fields)
            return Outcome(Verdict.PENDING, order_id=order_id)
        if refund.status != "COMPLETED":  # FAILED / CANCELLED
            release_refund_attempt(att, RefundStatus.FAILED, f"paypal_{refund.status.lower()}")
            alerts.alert(
                f"paypal-refund-failed-{att.pk}",
                "PayPal refund failed",
                f"Order {order.number}: a refund of {att.amount} EUR failed at PayPal.",
                portal_order_url(order),
            )
            return Outcome(Verdict.FAILED, order_id=order_id, reason=refund.status)
        reasons = _refund_misfit(order, att.capture, refund, reason=att.reason)
        if refund.amount != att.amount:
            reasons.append("amount_differs")
        if late:
            reasons.insert(0, "refund_after_failed")
        risk, flagged = "", ""
        if reasons:
            risk, flagged = _risk(
                order,
                reasons,
                "paypal_refund",
                key=f"paypal-risk-{refund.id}",
                title="PayPal refund needs a look",
                message=(
                    f"Order {order.number}: refund {refund.id} of {refund.amount} EUR was "
                    f"recorded ({', '.join(reasons)}). Check it."
                ),
            )

        def link(payment: Payment, credit: OrderCredit | None) -> None:
            att.status = RefundStatus.COMPLETED
            att.paypal_refund_id = refund.id
            att.payment = payment
            att.credit = credit
            att.finished_at = payment.created_at
            att.save(
                update_fields=["status", "paypal_refund_id", "payment", "credit", "finished_at"]
            )

        written = ledger_paypal.record_paypal_refund(
            order,
            refund_id=refund.id,
            amount=refund.amount,
            related_payment=att.capture,
            initiated_by=att.initiated_by,
            note=f"refund {att.reason}",
            link=link,
        )
    return Outcome(
        Verdict.RECORDED, payment=written.payment, order_id=order_id, flagged=flagged, risk=risk
    )


def record_dashboard_refund(capture_payment: Payment | int, refund: PayPalRefund) -> Outcome:
    """A refund made in the PayPal dashboard: the refund row is written with NO credit and the
    order is flagged `dashboard_refund` first, until the owner classifies it (S17)."""
    cap_id = capture_payment if isinstance(capture_payment, int) else capture_payment.pk
    order_id = Payment.objects.values_list("order_id", flat=True).get(pk=cap_id)
    with transaction.atomic():
        order = lock_order(order_id)
        capture = Payment.objects.get(pk=cap_id)
        existing = Payment.objects.filter(paypal_refund_id=refund.id).first()
        if existing is not None:
            return Outcome(Verdict.DUPLICATE, payment=existing, order_id=order_id)
        if capture.kind != PaymentKind.PAYMENT or capture.method != "paypal":
            raise ValidationFailed(
                errors={"capture": [Msg(gettext_noop("Not a PayPal capture row."))]}
            )
        mismatch = _refund_mismatch(capture, refund)
        if mismatch:
            alerts.money_risk(
                order,
                f"paypal_{mismatch}",
                key=f"paypal-refund-mismatch-{refund.id}",
                title="PayPal refund does not match",
                message=f"Order {order.number}: refund {refund.id} does not match its capture.",
            )
            return Outcome(Verdict.MISMATCH, order_id=order_id, reason=mismatch)
        if refund.status == "PENDING":
            return Outcome(Verdict.PENDING, order_id=order_id)
        if refund.status != "COMPLETED":
            return Outcome(Verdict.FAILED, order_id=order_id, reason=refund.status)
        # before the insert; over-capture shows in the ledger. Always on the timeline + alert,
        # also when the order is flagged for something else already (a chargeback, ...).
        newly = alerts.money_risk(
            order,
            FLAG_DASHBOARD,
            key=f"paypal-dashboard-refund-{refund.id}",
            title="Refund made in the PayPal dashboard",
            message=f"Order {order.number}: refund {refund.id} was made in PayPal. Classify it.",
        )
        order.refresh_from_db()
        flagged = FLAG_DASHBOARD if newly else ""

        def link(payment: Payment, credit: OrderCredit | None) -> None:
            RefundAttempt.objects.create(
                order=order,
                capture=capture,
                amount=refund.amount,
                reason=RefundReason.DASHBOARD,
                status=RefundStatus.COMPLETED,
                paypal_refund_id=refund.id,
                payment=payment,
                finished_at=payment.created_at,
            )

        written = ledger_paypal.record_paypal_refund(
            order,
            refund_id=refund.id,
            amount=refund.amount,
            related_payment=capture,
            with_credit=False,
            note="dashboard refund",
            link=link,
        )
    return Outcome(
        Verdict.RECORDED,
        payment=written.payment,
        order_id=order_id,
        flagged=flagged,
        risk=FLAG_DASHBOARD,
    )


def record_reversal(
    capture_payment: Payment | int, *, resource_id: str, amount: Decimal
) -> Outcome:
    """A chargeback / reversal PayPal made on one of our captures (re-fetched by the caller).
    The order is flagged FIRST (delivery blocked), then the row is written; the same resource
    twice writes once (`paypal_refund_id` is unique)."""
    if not valid_id(resource_id) or not _two_decimals(amount):
        raise ValidationFailed(errors={"reversal": [Msg(gettext_noop("Bad reversal resource."))]})
    cap_id = capture_payment if isinstance(capture_payment, int) else capture_payment.pk
    order_id = Payment.objects.values_list("order_id", flat=True).get(pk=cap_id)
    with transaction.atomic():
        order = lock_order(order_id)
        capture = Payment.objects.get(pk=cap_id)
        existing = Payment.objects.filter(paypal_refund_id=resource_id).first()
        if existing is not None:
            return Outcome(Verdict.DUPLICATE, payment=existing, order_id=order_id)
        if capture.kind != PaymentKind.PAYMENT or capture.method != "paypal":
            raise ValidationFailed(
                errors={"capture": [Msg(gettext_noop("Not a PayPal capture row."))]}
            )
        reasons = ["reversal"]
        if _capture_taken(capture) + amount > capture.amount:
            reasons.append("above_capture")
        risk, flagged = _risk(
            order,
            reasons,
            "paypal",
            key=f"paypal-risk-{resource_id}",
            title="PayPal reversal / chargeback",
            message=(
                f"Order {order.number}: PayPal reversed {amount} EUR ({resource_id}). "
                "Do not deliver until you checked it."
            ),
        )
        payment = ledger_paypal.record_paypal_reversal(
            order, resource_id=resource_id, amount=amount, related_payment=capture
        )
    return Outcome(Verdict.RECORDED, payment=payment, order_id=order_id, flagged=flagged, risk=risk)


# --- the owner classifies a dashboard refund (S18) ---------------------------------------------
def classify_dashboard_refund(
    refund_payment: Payment | int, *, reason: str, actor: Actor
) -> Outcome:
    """Owner only. Adds the credit for a dashboard refund row (same formula as a portal refund,
    allowed on a New order because it is tied to that row). It NEVER clears the review flag: the
    flag may hide another problem (a chargeback, a misfit) that this refund shares the order
    with, so the owner clears it explicitly with `clear_review` (the portal has the button)."""
    text = reason.strip()
    if not text:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
    pay_id = refund_payment if isinstance(refund_payment, int) else refund_payment.pk
    order_id = Payment.objects.values_list("order_id", flat=True).get(pk=pay_id)
    with transaction.atomic():
        order = lock_order(order_id)
        who = fresh_actor(actor, owner_only=True, what="Classifying a refund")
        forbid_own_order(order, who)
        row = Payment.objects.get(pk=pay_id)
        att = RefundAttempt.objects.select_for_update().filter(payment=row).first()
        if att is None or att.reason != RefundReason.DASHBOARD:
            raise PaymentRefused(Msg(gettext_noop("Only a dashboard refund is classified.")))
        credit = ledger_paypal.record_paypal_refund_credit(
            order, refund_payment=row, actor=who, reason=text
        )
        if credit is not None:
            att.credit = credit
            att.save(update_fields=["credit"])
    return Outcome(Verdict.RECORDED, payment=row, order_id=order_id)
