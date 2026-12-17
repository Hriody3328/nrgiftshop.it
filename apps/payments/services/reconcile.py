"""Reconcile: give every in-flight payment and refund an exit (plan-006 §Status table, S15, A2, A5,
A6, A8). Runs as a tick (every 5 min): oldest work first, at most 20 attempts and 20 refund
attempts and 60 s per run, so one slow PayPal call cannot starve the rest.

Reads PayPal by id (GET order / capture / refund) and acts through `attempts.resume_capture`,
`attempts.finish_from_order`, `gate.record_capture` and `refunds.retry_refund`. It never writes a
ledger row itself. Every status change of an in-flight item goes through `release_attempt` /
`release_refund_attempt` (or the gate) under the Order lock; no HTTP happens under a lock.
"""

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from django.db import transaction
from django.db.models import Case, F, IntegerField, Q, Value, When
from django.utils import timezone

from apps.orders.emails import portal_order_url
from apps.orders.errors import OrderError
from apps.orders.models import Order
from apps.orders.services._common import lock_order
from integrations.paypal import NotFound, PayPalError, get_paypal_client

from ..errors import AttemptRefused, PaymentsError
from ..hooks import release_attempt
from ..models import AttemptStatus, PaymentAttempt, RefundAttempt, RefundStatus
from . import alerts, attempts, gate, refunds

logger = logging.getLogger(__name__)

NO_ORDER_MAX = timedelta(minutes=10)  # `created` without a PayPal order id
SETTLE = timedelta(minutes=3)  # a younger `created` attempt may still be in the customer's hands
CAPTURING_MAX = timedelta(minutes=30)
CAPTURING_RUNS = 3  # resume_capture tries per attempt (`check_count`)
PENDING_MAX = timedelta(hours=24)
FINAL_WINDOW = timedelta(hours=72)  # A2
FINAL_EVERY = timedelta(minutes=30)
REFUND_PENDING_MAX = timedelta(hours=24)
GRACE = attempts.CAPTURE_GRACE  # a request of the owner / customer may still be running
FINAL_RESERVE_DIVISOR = 4  # at least limit // 4 of each run (5 of 20) go to final checks

CLOSED_WITHOUT_MONEY = (
    AttemptStatus.DECLINED,
    AttemptStatus.VOIDED,
    AttemptStatus.EXPIRED,
    AttemptStatus.FAILED,
)

Stats = dict[str, int]


def _release(
    attempt_id: int, from_statuses: tuple[str, ...], status: str, reason: str, **fields: Any
) -> bool:
    """Order lock first, then the attempt; only moves it if it is still in `from_statuses`."""
    order_id = PaymentAttempt.objects.values_list("order_id", flat=True).get(pk=attempt_id)
    with transaction.atomic():
        lock_order(order_id)
        attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt_id)
        if attempt.status not in from_statuses:
            return False
        release_attempt(attempt, status, reason, **fields)
    return True


def _held_for_too_long(attempt: PaymentAttempt, now: datetime) -> timedelta:
    return now - (attempt.capture_started_at or attempt.created_at)


# --- one attempt -------------------------------------------------------------------------------
def _created(attempt: PaymentAttempt, now: datetime, stats: Stats) -> None:
    if not attempt.paypal_order_id:
        if now - attempt.created_at > NO_ORDER_MAX and _release(
            attempt.pk, (AttemptStatus.CREATED,), AttemptStatus.EXPIRED, "no_paypal_order"
        ):
            stats["expired"] += 1
        return
    try:
        order = get_paypal_client().get_order(attempt.paypal_order_id)
    except NotFound:
        if _release(attempt.pk, (AttemptStatus.CREATED,), AttemptStatus.EXPIRED, "paypal_404"):
            stats["expired"] += 1
        return
    if order.captures or order.status == "COMPLETED":
        attempts.finish_from_order(attempt.pk)
        stats["finished"] += 1
    elif order.status == "APPROVED":
        if attempt.status_reason != "instrument_declined":  # the buyer must pick another source
            _approved_created(attempt, now, stats)
    elif order.status == "VOIDED":
        if _release(attempt.pk, (AttemptStatus.CREATED,), AttemptStatus.EXPIRED, "paypal_voided"):
            stats["expired"] += 1
    elif (
        order.status in ("CREATED", "PAYER_ACTION_REQUIRED")
        and attempt.expires_at <= now
        and _release(attempt.pk, (AttemptStatus.CREATED,), AttemptStatus.EXPIRED, "expired")
    ):
        stats["expired"] += 1


def _created_verdict(attempt_id: int, now: datetime) -> str:
    """`ok` / `expired` / `not_payable` / `gone`, read under the Order lock."""
    order_id = PaymentAttempt.objects.values_list("order_id", flat=True).get(pk=attempt_id)
    with transaction.atomic():
        order = lock_order(order_id)
        fresh = PaymentAttempt.objects.select_for_update().get(pk=attempt_id)
        if fresh.status != AttemptStatus.CREATED:
            return "gone"
        if fresh.expires_at <= now:
            return "expired"
        try:
            amount = attempts.expected_amount(order, fresh.purpose, now, creating=False)
        except AttemptRefused:
            return "not_payable"
        return "ok" if amount == fresh.amount else "not_payable"


def _approved_created(attempt: PaymentAttempt, now: datetime, stats: Stats) -> None:
    """PayPal shows the buyer approved (the browser was closed before our capture call)."""
    verdict = _created_verdict(attempt.pk, now)
    if verdict == "ok":
        attempts.resume_capture(attempt.pk)
        stats["captured"] += 1
    elif verdict == "expired":
        if _release(attempt.pk, (AttemptStatus.CREATED,), AttemptStatus.EXPIRED, "expired"):
            stats["expired"] += 1
    elif verdict == "not_payable" and _release(
        attempt.pk, (AttemptStatus.CREATED,), AttemptStatus.VOIDED, "not_payable_approved"
    ):
        stats["voided"] += 1


def _capturing(attempt: PaymentAttempt, now: datetime, stats: Stats) -> None:
    over = _held_for_too_long(attempt, now) > CAPTURING_MAX
    order = None
    reason = ""
    if attempt.paypal_order_id:
        try:
            order = get_paypal_client().get_order(attempt.paypal_order_id)
        except NotFound:
            order = None
            reason = "paypal_404"
        except PayPalError:
            # We learned nothing (timeout, bad answer, unusable amount). Before the limit nothing
            # changes; after it the money may exist, so it goes to the owner, never to `failed`.
            if over:
                _unverified(attempt, stats)
                return
            raise
    else:
        reason = "no_paypal_order"
    if order is not None and (order.captures or order.status == "COMPLETED"):
        attempts.finish_from_order(attempt.pk)
        stats["finished"] += 1
        if over:  # the gate may not have closed it (GET capture failed, orphan verdict...)
            _unverified(attempt, stats)
        return
    if order is not None and order.status == "APPROVED":
        if over:
            _stuck(attempt, stats)
        elif attempt.check_count < CAPTURING_RUNS:
            PaymentAttempt.objects.filter(pk=attempt.pk).update(check_count=F("check_count") + 1)
            attempts.resume_capture(attempt.pk)  # the SAME request id (S6)
            stats["captured"] += 1
        return
    if over:
        _stuck(attempt, stats)
        return
    # Not approved (or unknown to PayPal): nothing was captured. A new capture try, new id (A6).
    why = "not_approved" if order is not None else reason
    if _release(
        attempt.pk,
        (AttemptStatus.CAPTURING,),
        AttemptStatus.CREATED,
        why,
        capture_try=attempt.capture_try + 1,
        capture_started_at=now,  # the "touched" stamp and the timer of the next try
        check_count=0,
    ):
        stats["reopened"] += 1


def _stuck(attempt: PaymentAttempt, stats: Stats) -> None:
    """Over 30 min in `capturing` and PayPal SHOWS no capture: stop holding the order."""
    if _release(attempt.pk, (AttemptStatus.CAPTURING,), AttemptStatus.FAILED, "stuck_capturing"):
        stats["failed"] += 1
        order = Order.objects.get(pk=attempt.order_id)
        alerts.alert(
            f"paypal-stuck-{attempt.pk}",
            "PayPal payment attempt stuck",
            f"Order {order.number}: a payment attempt was stuck for over 30 minutes and was "
            "closed. If the customer says they paid, look in PayPal.",
            portal_order_url(order),
        )


def _unverified(attempt: PaymentAttempt, stats: Stats) -> None:
    """Over 30 min in `capturing` and we could not VERIFY what PayPal holds: money may exist, so
    the attempt goes to the owner (`needs_owner`, not `failed`) and the order is flagged, which
    still blocks expiry and delivery. A late capture is then booked (and flagged) by the gate."""
    with transaction.atomic():
        order = lock_order(attempt.order_id)
        fresh = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
        if fresh.status != AttemptStatus.CAPTURING:
            return  # the gate / another worker finished it meanwhile
        alerts.money_risk(
            order,
            "payment_unverified",
            key=f"paypal-unverified-{attempt.pk}",
            title="PayPal payment could not be verified",
            message=(
                f"Order {order.number}: a payment attempt could not be verified at PayPal for "
                "over 30 minutes. The customer may have paid: look in PayPal before cancelling "
                "or delivering."
            ),
        )
        release_attempt(fresh, AttemptStatus.NEEDS_OWNER, "payment_unverified")
    stats["flagged"] += 1


def _flag_pending_long(attempt: PaymentAttempt, stats: Stats) -> None:
    order = Order.objects.get(pk=attempt.order_id)
    with transaction.atomic():
        locked = lock_order(order.pk)
        alerts.money_risk(
            locked,
            "payment_pending_long",
            key=f"paypal-pending-long-{attempt.pk}",
            title="PayPal payment pending for over a day",
            message=(
                f"Order {order.number}: PayPal still shows a payment as pending after 24 hours."
            ),
        )
    stats["flagged"] += 1


def _pending(attempt: PaymentAttempt, now: datetime, stats: Stats) -> None:
    error: PayPalError | None = None
    try:
        if not attempt.paypal_capture_id:
            attempts.finish_from_order(attempt.pk)
        else:
            capture = get_paypal_client().get_capture(attempt.paypal_capture_id)
            gate.record_capture(capture, attempt=attempt)
            stats["finished"] += 1
    except PayPalError as exc:  # InvalidAmount, a timeout...: the 24 h limit still applies
        error = exc
    fresh = PaymentAttempt.objects.get(pk=attempt.pk)
    if fresh.status == AttemptStatus.PENDING and _held_for_too_long(fresh, now) > PENDING_MAX:
        _flag_pending_long(fresh, stats)
    if error is not None:
        raise error


def _final_check(attempt: PaymentAttempt, now: datetime, stats: Stats) -> None:
    """A2: one GET order for an attempt that ended without money. A capture made outside our
    server (the SDK's own `actions.order.capture()`) shows up here; the gate flags it (S4). A
    capture that is still PENDING keeps the attempt in the final check until it settles."""
    try:
        order = get_paypal_client().get_order(attempt.paypal_order_id or "")
    except NotFound:
        return
    finally:
        PaymentAttempt.objects.filter(pk=attempt.pk).update(final_check_at=now)
    if order.captures or order.status == "COMPLETED":
        attempts.finish_from_order(attempt.pk)
        stats["late_captures"] += 1


# --- one refund attempt ------------------------------------------------------------------------
def _refund(ra_id: int, now: datetime, stats: Stats) -> None:
    before = RefundAttempt.objects.get(pk=ra_id)
    if before.status != RefundStatus.PENDING:
        return
    if now - (before.first_call_at or before.created_at) < GRACE:
        return  # the owner's own request may still be running: do not race it
    result = refunds.retry_refund(ra_id, now=now)
    if result.status != RefundStatus.PENDING:
        stats["refunds_finished"] += 1
    elif now - result.created_at > REFUND_PENDING_MAX:
        order = Order.objects.get(pk=result.order_id)
        with transaction.atomic():
            lock_order(order.pk)
            alerts.money_risk(
                order,
                "refund_pending_long",
                key=f"paypal-refund-pending-long-{result.pk}",
                title="PayPal refund pending for over a day",
                message=(
                    f"Order {order.number}: a refund of {result.amount} EUR is still pending "
                    "at PayPal."
                ),
            )
        stats["flagged"] += 1


# --- the run -----------------------------------------------------------------------------------
def _guarded(work: Callable[[], None], label: str, stats: Stats) -> None:
    """One bad item must not stop the run: log it, count it, go on."""
    try:
        work()
    except (PayPalError, PaymentsError, OrderError) as exc:
        stats["errors"] += 1
        logger.warning("reconcile %s: %s", label, type(exc).__name__)
    except Exception:
        stats["errors"] += 1
        logger.exception("reconcile %s failed", label)


def run_reconcile(*, budget_seconds: int = 60, limit: int = 20) -> dict[str, int]:
    """Apply the status table and the refund rules. Returns counters (also for the tick log)."""
    deadline = time.monotonic() + budget_seconds
    now = timezone.now()
    stats: Stats = dict.fromkeys(
        (
            "refunds_checked",
            "attempts_checked",
            "final_checks",
            "expired",
            "voided",
            "failed",
            "reopened",
            "captured",
            "finished",
            "late_captures",
            "refunds_finished",
            "flagged",
            "errors",
        ),
        0,
    )
    refund_ids = list(
        RefundAttempt.objects.filter(status=RefundStatus.PENDING)
        .order_by("created_at", "id")
        .values_list("pk", flat=True)[:limit]
    )
    for ra_id in refund_ids:
        if time.monotonic() >= deadline:
            return stats
        stats["refunds_checked"] += 1
        _guarded(partial(_refund, ra_id, now, stats), f"refund#{ra_id}", stats)

    open_ids = list(
        PaymentAttempt.objects.filter(
            Q(status__in=[AttemptStatus.CAPTURING, AttemptStatus.PENDING])
            | Q(status=AttemptStatus.CREATED, created_at__lte=now - SETTLE)
        )
        .order_by(
            Case(
                When(status=AttemptStatus.CAPTURING, then=Value(0)),
                When(status=AttemptStatus.PENDING, then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
            F("last_checked_at").asc(nulls_first=True),
            "id",
        )
        .values_list("pk", flat=True)[:limit]
    )
    for attempt_id in open_ids:
        if time.monotonic() >= deadline:
            return stats
        stats["attempts_checked"] += 1
        _guarded(
            partial(_open_attempt, attempt_id, now, stats),
            f"attempt#{attempt_id}",
            stats,
        )

    # Final checks always get a share of the run (a loop of new attempts must not starve them).
    room = max(limit - len(open_ids), limit // FINAL_RESERVE_DIVISOR)
    if room > 0:
        final_ids = list(
            PaymentAttempt.objects.filter(paypal_order_id__isnull=False)
            .filter(_final_candidates(now))
            .filter(Q(final_check_at__isnull=True) | Q(final_check_at__lte=now - FINAL_EVERY))
            .order_by(F("final_check_at").asc(nulls_first=True), "id")
            .values_list("pk", flat=True)[:room]
        )
        for attempt_id in final_ids:
            if time.monotonic() >= deadline:
                return stats
            stats["final_checks"] += 1
            _guarded(
                partial(_final, attempt_id, now, stats),
                f"final#{attempt_id}",
                stats,
            )
    return stats


def _final_candidates(now: datetime) -> Q:
    """Closed without money inside the 72 h window, or (any age) closed while its capture is
    still PENDING at PayPal: that one is watched until it settles."""
    return (
        Q(status__in=CLOSED_WITHOUT_MONEY, finished_at__gte=now - FINAL_WINDOW)
        | Q(
            status__in=(*CLOSED_WITHOUT_MONEY, AttemptStatus.NEEDS_OWNER),
            last_paypal_status="PENDING",
            paypal_capture_id__isnull=False,
        )
        # a capture we could not verify (`_unverified`): PayPal may hold the money, so keep
        # looking for the whole window; the gate books it (flagged) once PayPal answers.
        | Q(
            status=AttemptStatus.NEEDS_OWNER,
            status_reason="payment_unverified",
            payment__isnull=True,
            finished_at__gte=now - FINAL_WINDOW,
        )
    )


def _open_attempt(attempt_id: int, now: datetime, stats: Stats) -> None:
    attempt = PaymentAttempt.objects.get(pk=attempt_id)
    if (
        attempt.status in (AttemptStatus.CREATED, AttemptStatus.CAPTURING)
        and attempt.capture_started_at is not None
        and now - attempt.capture_started_at < GRACE
    ):
        return  # a live capture request (or a retry in the customer's hands) owns it right now
    try:
        if attempt.status == AttemptStatus.CREATED:
            _created(attempt, now, stats)
        elif attempt.status == AttemptStatus.CAPTURING:
            _capturing(attempt, now, stats)
        elif attempt.status == AttemptStatus.PENDING:
            _pending(attempt, now, stats)
    finally:
        PaymentAttempt.objects.filter(pk=attempt_id).update(last_checked_at=now)


def _final(attempt_id: int, now: datetime, stats: Stats) -> None:
    attempt = PaymentAttempt.objects.get(pk=attempt_id)
    if attempt.status in (*CLOSED_WITHOUT_MONEY, AttemptStatus.NEEDS_OWNER):
        _final_check(attempt, now, stats)
