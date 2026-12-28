"""Reconcile: give every in-flight payment and refund an exit (plan-006 §Status table, S15, A2, A5,
A6, A8). Runs as a tick (every 5 min): oldest work first, at most 20 attempts and 20 refund
attempts and 60 s per run, so one slow PayPal call cannot starve the rest.

The run also looks after return refunds (plan-012, `resync_return_parts`; local data only).

`check_order` is the same work for one order, on demand, within a web request (plan-024).

Reads PayPal by id (GET order / capture / refund) and acts through `attempts.resume_capture`,
`attempts.finish_from_order`, `gate.record_capture` and `refunds.retry_refund`. It never writes a
ledger row itself. Every status change of an in-flight item goes through `release_attempt` /
`release_refund_attempt` (or the gate) under the Order lock; no HTTP happens under a lock.
"""

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from functools import partial
from typing import Any

from django.db import transaction
from django.db.models import Case, Exists, F, IntegerField, OuterRef, Q, Value, When
from django.utils import timezone

from apps.orders.emails import portal_order_url, portal_return_url
from apps.orders.errors import OrderError
from apps.orders.models import (
    CustomerReturn,
    Order,
    ReturnPartKind,
    ReturnPartStatus,
    ReturnRefund,
    ReturnStatus,
)
from apps.orders.selectors import balance
from apps.orders.services._common import lock_order
from integrations.paypal import NotFound, PayPalError, get_paypal_client

from ..errors import AttemptConflict, AttemptRefused, PaymentDeclined, PaymentsError
from ..hooks import has_payment_in_flight, release_attempt
from ..models import (
    OPEN_ATTEMPT_STATUSES,
    AttemptStatus,
    PaymentAttempt,
    RefundAttempt,
    RefundStatus,
)
from . import alerts, attempts, gate, refunds, return_refunds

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
RETURN_PART_PENDING_MAX = timedelta(minutes=15)  # pending with nothing sent for it
RETURN_RECEIVE_MAX = timedelta(days=30)  # approved, the goods never came
RETURN_ALERT_LIMIT = 200
# `check_order`: one deadline for the whole web request (gunicorn kills a worker at 30 s)
CHECK_BUDGET = 24.0
CHECK_GET_TIMEOUT = 8.0  # one PayPal GET
CHECK_CAPTURE_NEEDS = 15.0  # the client's bound for the capture call: do not start it with less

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


# --- return refunds (plan-012) -----------------------------------------------------------------
def resync_return_parts(now: datetime, stats: Stats, *, limit: int = 20) -> None:
    """Settle the PayPal return parts a sync missed, then tell the owners (once each) about
    parts nobody is sending and returns that were never received."""
    mine = RefundAttempt.objects.filter(return_part_id=OuterRef("pk"))
    live = mine.filter(status__in=return_refunds.LIVE_STATUSES)
    missed = (
        ReturnRefund.objects.filter(kind=ReturnPartKind.PAYPAL)
        .exclude(status=ReturnPartStatus.COMPLETED)
        .filter(
            Q(Exists(mine.filter(status=RefundStatus.COMPLETED)))
            | Q(Exists(mine), ~Exists(live), status=ReturnPartStatus.PENDING)
        )
    )
    order_ids = list(
        missed.order_by("customer_return__order_id")
        .values_list("customer_return__order_id", flat=True)
        .distinct()[:limit]
    )
    for order_id in order_ids:
        _guarded(partial(_resync_order, order_id, stats), f"return order#{order_id}", stats)

    old = ReturnRefund.objects.filter(
        ~Exists(live),
        kind=ReturnPartKind.PAYPAL,
        status=ReturnPartStatus.PENDING,
        customer_return__status=ReturnStatus.REFUNDING,
        created_at__lte=now - RETURN_PART_PENDING_MAX,
    ).select_related("customer_return__order")
    done = Exists(mine.filter(status=RefundStatus.COMPLETED))
    for part in old.filter(done).order_by("pk")[:RETURN_ALERT_LIMIT]:
        ret = part.customer_return
        alerts.alert(
            f"return-unmatched:{part.pk}",
            "Return refund not matched",
            f"Return {ret.number} for order {ret.order.number}: PayPal completed a refund of "
            f"{part.amount} EUR but the return is not updated yet. Do not refund it again.",
            portal_return_url(ret.number),
        )
        stats["return_alerts"] += 1

    for part in old.filter(~done).order_by("pk")[:RETURN_ALERT_LIMIT]:  # nothing completed
        ret = part.customer_return
        alerts.alert(
            f"return-stuck:{part.pk}",
            "Return refund not sent",
            f"Return {ret.number} for order {ret.order.number}: a PayPal refund of "
            f"{part.amount} EUR is still waiting and nothing is being sent. Open the return.",
            portal_return_url(ret.number),
        )
        stats["return_alerts"] += 1

    # only `unknown` attempts with a PayPal refund id (`_stranded`): nothing else frees these
    stranded = (
        ReturnRefund.objects.filter(
            Exists(mine.filter(status=RefundStatus.UNKNOWN, paypal_refund_id__isnull=False)),
            ~Exists(
                mine.filter(
                    Q(status__in=[RefundStatus.PENDING, RefundStatus.COMPLETED])
                    | Q(status=RefundStatus.UNKNOWN, paypal_refund_id__isnull=True)
                )
            ),
            kind=ReturnPartKind.PAYPAL,
            status=ReturnPartStatus.PENDING,
            customer_return__status=ReturnStatus.REFUNDING,
            created_at__lte=now - RETURN_PART_PENDING_MAX,
        )
        .select_related("customer_return__order")
        .order_by("pk")
    )
    for part in stranded[:RETURN_ALERT_LIMIT]:
        ret = part.customer_return
        alerts.alert(
            f"return-stranded:{part.pk}",
            "Return refund cannot be confirmed",
            f"Return {ret.number} for order {ret.order.number}: PayPal has a refund of "
            f"{part.amount} EUR it cannot confirm. Check it in PayPal, then open the return.",
            portal_return_url(ret.number),
        )
        stats["return_alerts"] += 1

    waiting = CustomerReturn.objects.filter(
        status=ReturnStatus.APPROVED, approved_at__lte=now - RETURN_RECEIVE_MAX
    ).select_related("order")
    for ret in waiting.order_by("pk")[:RETURN_ALERT_LIMIT]:
        alerts.alert(
            f"return-not-received:{ret.pk}",
            "Return not received",
            f"Return {ret.number} for order {ret.order.number} was approved over "
            f"{RETURN_RECEIVE_MAX.days} days ago and has not arrived.",
            portal_return_url(ret.number),
        )
        stats["return_alerts"] += 1


def _resync_order(order_id: int, stats: Stats) -> None:
    with transaction.atomic():
        return_refunds.sync_return_parts(lock_order(order_id))
    stats["returns_synced"] += 1


# --- the run -----------------------------------------------------------------------------------
def _guarded(work: Callable[[], None], label: str, stats: Stats) -> None:
    """One bad item must not stop the run: log it, count it, go on."""
    try:
        work()
    except PaymentDeclined:  # PayPal's answer, already in the attempt
        stats["declined"] += 1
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
            "returns_synced",
            "return_alerts",
            "declined",
            "flagged",
            "errors",
        ),
        0,
    )
    _guarded(partial(resync_return_parts, now, stats, limit=limit), "return parts", stats)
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


# --- one order, on demand (plan-024 "Check payment") --------------------------------------------
class CheckResult(StrEnum):
    PAID = "paid"  # PayPal money is in the ledger (the order may be delivered or flagged)
    IN_PROCESS = "in_process"  # running, pending or approved: do not take other money
    DECLINED = "declined"  # the capture was declined: the customer may try again
    WAITING = "waiting"  # nothing to do: no open attempt, or not approved yet
    UNAVAILABLE = "unavailable"  # PayPal did not answer and nothing is known to be in flight


def check_order(order_id: int) -> CheckResult:
    """Ask PayPal about the order's open attempt now: no `SETTLE` wait, but the `GRACE` of a
    capture call stays. All PayPal calls share one deadline (`CHECK_BUDGET`) and none is made
    under the Order lock: call it outside any transaction. What is left undone (no time, no
    answer) stays for the reconcile tick. The answer is read from the database afterwards."""
    deadline = attempts._monotonic() + CHECK_BUDGET
    attempt = (
        PaymentAttempt.objects.filter(
            order_id=order_id,
            status__in=OPEN_ATTEMPT_STATUSES,
            paypal_order_id__isnull=False,
        )
        .order_by("-seq")
        .first()
    )
    found = CheckResult.WAITING
    if attempt is not None:
        try:
            found = _check_attempt(attempt, deadline)
        except PaymentDeclined:
            found = CheckResult.DECLINED
        except AttemptConflict:  # PayPal says "not approved"
            found = CheckResult.WAITING
        except PayPalError as exc:
            logger.warning("check order#%s: %s", order_id, type(exc).__name__)
            found = CheckResult.UNAVAILABLE
    order = Order.objects.filter(pk=order_id).first()
    if order is None:
        return found
    if balance(order).paypal_net > 0:
        return CheckResult.PAID
    return CheckResult.IN_PROCESS if has_payment_in_flight(order) else found


def _check_attempt(attempt: PaymentAttempt, deadline: float) -> CheckResult:
    """What PayPal knows about one open attempt, acted on. PayPal errors of our own GETs are
    raised. The caller lets the database overrule the answer."""
    started = attempt.capture_started_at
    if (
        attempt.status != AttemptStatus.PENDING
        and started is not None
        and timezone.now() - started < GRACE
    ):
        return CheckResult.WAITING  # a capture request (or a retry) owns it right now

    def timeout() -> float:
        return min(CHECK_GET_TIMEOUT, deadline - attempts._monotonic())

    if attempt.status == AttemptStatus.PENDING and attempt.paypal_capture_id:
        capture = get_paypal_client().get_capture(attempt.paypal_capture_id, timeout=timeout())
        gate.record_capture(capture, attempt=attempt)
        return CheckResult.WAITING
    response = get_paypal_client().get_order(attempt.paypal_order_id or "", timeout=timeout())
    if response.captures or response.status == "COMPLETED":
        attempts.finish_order(attempt.pk, response, deadline=deadline)
        return CheckResult.IN_PROCESS  # money may exist even when we could not verify it yet
    if (
        response.status != "APPROVED"
        or attempt.status == AttemptStatus.PENDING
        or attempt.status_reason == "instrument_declined"  # the buyer must pick another source
    ):
        return CheckResult.WAITING
    if deadline - attempts._monotonic() < CHECK_CAPTURE_NEEDS:
        return CheckResult.IN_PROCESS  # no time to capture: the tick does it
    result = attempts.resume_capture(attempt.pk, deadline=deadline)
    if result is None:  # expired, no longer payable, or another worker has it
        return CheckResult.WAITING
    return CheckResult.IN_PROCESS if result.result == "pending" else CheckResult.WAITING
