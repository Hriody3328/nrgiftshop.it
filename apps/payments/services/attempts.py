"""Payment attempts: create the PayPal order, capture it, resume it (plan-006 §Pay, S5-S15).

Two-phase on purpose: every PayPal call runs BETWEEN two short transactions, never under a lock
(the fake client fails a test that tries). Every state change happens under the Order row lock
(Order first, then its attempts). The money itself is written only by `gate.record_capture`.
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from django.contrib.sessions.backends.base import SessionBase
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import log_activity
from apps.orders import tokens
from apps.orders.models import Channel, Order, OrderStatus
from apps.orders.selectors import balance
from apps.orders.services import pay_token
from apps.orders.services._common import lock_order
from integrations.paypal import (
    AlreadyCaptured,
    Declined,
    NotApproved,
    PayPalCapture,
    PayPalError,
    PayPalOrder,
    get_paypal_client,
)

from ..errors import (
    AttemptConflict,
    AttemptRefused,
    OrderNotFound,
    PaymentDeclined,
    RestartRequired,
    ServiceUnavailable,
)
from ..hooks import has_payment_in_flight, release_attempt
from ..models import OPEN_ATTEMPT_STATUSES, AttemptPurpose, AttemptStatus, PaymentAttempt
from . import gate

logger = logging.getLogger(__name__)

PAYABLE = gate.PAYABLE  # one definition of "an order that can still be paid"
ATTEMPT_MINUTES = 60
MAX_ATTEMPTS_PER_HOUR = 10  # new attempts per order: a loop of creates must not starve reconcile
# One capture request must end well inside the gunicorn timeout (30 s, sync workers): the capture
# call is bounded by the client (15 s); the GET capture after it gets what is left of this budget.
REQUEST_BUDGET = 25.0
MIN_GET_BUDGET = 5.0
MIN_LEFT = timedelta(minutes=2)  # A / B attempts are refused this close to the order's expiry
# A `created` attempt without a PayPal order id this young is still waiting for PayPal's create
# answer (token 8 s + create 15 s at most): a second create gets 409 instead of voiding it, so a
# burst of creates (a double click, or someone holding the QR) cannot burn the hourly cap.
CREATE_GRACE = timedelta(seconds=30)
INSTRUMENT_DECLINED = "INSTRUMENT_DECLINED"
CAPTURE_GRACE = timedelta(seconds=90)  # a capture request of the browser may still be running


class Access(StrEnum):
    """What the caller proved. The VIEW check (`can_view`) and the pay-grant check
    (`has_pay_grant`) are done by the view; the service re-checks what it can under the lock."""

    VIEW = "view"  # the owning account or a session view grant: any purpose
    # a QR pay grant: `balance` (or `full` for a held counter sale), only while the token is unused
    PAY = "pay"


@dataclass(frozen=True)
class CaptureResult:
    result: str  # paid | partly_paid | pending | review
    order_number: str
    balance_due: Decimal


def _monotonic() -> float:
    return time.monotonic()  # a seam: tests move this clock


def _audit(action: str, attempt: PaymentAttempt, **data: Any) -> None:
    """One ActivityLog row. Ids and PayPal's debug_id only: never payer data (S19, S20)."""
    log_activity(
        action,
        actor=None,
        object_type="payments.paymentattempt",
        object_id=attempt.pk,
        data={"order_id": attempt.order_id, "purpose": attempt.purpose, **data},
    )


def _audit_error(action: str, attempt: PaymentAttempt, exc: PayPalError) -> None:
    _audit(
        action,
        attempt,
        error=type(exc).__name__,
        debug_id=exc.debug_id,
        issue=exc.issue,
        http=exc.status_code,
    )


# --- rules (S5, §API purpose rules) ------------------------------------------------------------
def expected_amount(order: Order, purpose: str, now: datetime, *, creating: bool) -> Decimal:
    """The amount the server fixes for this purpose (S5), or an `AttemptRefused` with the
    §API code. Reads the ledger, so call it under the Order lock."""
    if order.needs_review:
        raise AttemptRefused(code="review")
    b = balance(order)
    if purpose == AttemptPurpose.BALANCE:
        if order.status not in PAYABLE:
            raise AttemptRefused(code="not_payable")
        if b.balance <= 0:
            raise AttemptRefused(code="nothing_due")
        return b.balance
    option = "A" if purpose == AttemptPurpose.FULL else "B"
    if order.status != OrderStatus.NEW:
        raise AttemptRefused(code="not_payable")
    if order.payment_option != option:
        raise AttemptRefused(code="wrong_purpose")
    if b.balance <= 0:
        raise AttemptRefused(code="nothing_due")
    if b.paid != 0:
        raise AttemptRefused(code="not_payable")
    if creating and (order.expires_at is None or order.expires_at - now < MIN_LEFT):
        raise AttemptRefused(code="expired")
    return order.total if purpose == AttemptPurpose.FULL else order.deposit_amount


def _grant_may_pay(order: Order, purpose: str) -> bool:
    """A pay grant pays the balance; `full` only for a counter sale held in New (plan-024)."""
    if purpose == AttemptPurpose.BALANCE:
        return True
    return (
        purpose == AttemptPurpose.FULL
        and order.channel == Channel.STORE
        and order.status == OrderStatus.NEW
    )


def _check_pay_access(order: Order, purpose: str) -> None:
    """Only what `_grant_may_pay` allows, and only while the QR token is live (S12)."""
    if not _grant_may_pay(order, purpose):
        raise OrderNotFound
    if not pay_token.pay_token_live(order):
        raise OrderNotFound


def _grant_limit(
    order: Order, access: Access, grant_expires_at: datetime | None
) -> datetime | None:
    if access != Access.PAY:
        return None
    limit = order.pay_token_expires_at
    if limit is None:
        return grant_expires_at
    return min(limit, grant_expires_at) if grant_expires_at else limit


# --- create (§Pay step 2) ----------------------------------------------------------------------
def create_attempt(
    order_number: str,
    purpose: str,
    *,
    access: Access,
    user: User | None = None,
    session_hash: str = "",
    grant_expires_at: datetime | None = None,
) -> str:
    """tx 1 (rules, void the older `created` attempt, insert) -> PayPal create -> tx 2 (store the
    PayPal order id). Returns the PayPal order id for the SDK. A live `created` attempt for the
    same purpose and amount is returned as it is (no new PayPal order); more than
    `MAX_ATTEMPTS_PER_HOUR` new attempts per order are refused. Raises `OrderNotFound` (404),
    `AttemptRefused` / `AttemptConflict` (409), `ServiceUnavailable` (503)."""
    if purpose not in AttemptPurpose.values:
        raise AttemptRefused(code="wrong_purpose")
    order_id = Order.objects.filter(number=order_number).values_list("pk", flat=True).first()
    if order_id is None:
        raise OrderNotFound
    now = timezone.now()
    with transaction.atomic():
        order = lock_order(order_id)
        if access == Access.PAY:
            _check_pay_access(order, purpose)
        # Order first (above), then this order's attempts.
        list(PaymentAttempt.objects.select_for_update().filter(order=order))
        if has_payment_in_flight(order):
            raise AttemptRefused(code="payment_in_progress")
        amount = expected_amount(order, purpose, now, creating=True)
        reusable = (
            PaymentAttempt.objects.filter(
                order=order,
                status=AttemptStatus.CREATED,
                purpose=purpose,
                amount=amount,
                via_pay_token=access == Access.PAY,
                expires_at__gt=now + MIN_LEFT,  # not one the buyer could not finish paying
                paypal_order_id__isnull=False,
            )
            .order_by("-seq")
            .first()
        )
        if reusable is not None and reusable.paypal_order_id:
            return reusable.paypal_order_id  # same purpose and amount: no second PayPal order
        if PaymentAttempt.objects.filter(
            order=order,
            status=AttemptStatus.CREATED,
            paypal_order_id__isnull=True,
            created_at__gt=now - CREATE_GRACE,
        ).exists():
            raise AttemptRefused(code="payment_in_progress")
        recent = PaymentAttempt.objects.filter(
            order=order, created_at__gte=now - timedelta(hours=1)
        ).count()
        if recent >= MAX_ATTEMPTS_PER_HOUR:
            raise AttemptRefused(code="too_many_attempts")
        PaymentAttempt.objects.filter(order=order, status=AttemptStatus.CREATED).update(
            status=AttemptStatus.VOIDED, status_reason="replaced", finished_at=now
        )
        seq = (PaymentAttempt.objects.filter(order=order).aggregate(m=Max("seq"))["m"] or 0) + 1
        expires = now + timedelta(minutes=ATTEMPT_MINUTES)
        if purpose != AttemptPurpose.BALANCE and order.expires_at is not None:
            expires = min(expires, order.expires_at)
        limit = _grant_limit(order, access, grant_expires_at)
        if limit is not None:
            expires = min(expires, limit)
        attempt = PaymentAttempt.objects.create(
            order=order,
            purpose=purpose,
            amount=amount,
            seq=seq,
            invoice_id=f"{order.number}-{seq}",
            created_by=user if user is not None and user.is_authenticated else None,
            session_hash=session_hash[:64],
            via_pay_token=access == Access.PAY,
            expires_at=expires,
        )
        language = order.language
        _audit("payments.attempt_created", attempt, amount=str(amount), seq=seq)
    return _create_at_paypal(attempt, language)


def _create_at_paypal(attempt: PaymentAttempt, language: str) -> str:
    client = get_paypal_client()
    try:
        created: PayPalOrder = client.create_order(
            amount=attempt.amount,
            currency=attempt.currency,
            custom_id=str(attempt.public_id),
            invoice_id=attempt.invoice_id,
            request_id=str(uuid.uuid5(attempt.public_id, "create")),
            locale=language,
            description=f"NR Gift Shop {attempt.invoice_id}",
        )
    except PayPalError as exc:
        _audit_error("payments.create_failed", attempt, exc)
        _fail_unstarted(attempt.pk)
        raise ServiceUnavailable from exc
    sane = (
        created.status in ("CREATED", "PAYER_ACTION_REQUIRED")
        and created.amount == attempt.amount
        and created.currency == attempt.currency
        and created.custom_id == str(attempt.public_id)
    )
    with transaction.atomic():
        lock_order(attempt.order_id)
        locked = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)
        if locked.status != AttemptStatus.CREATED:  # voided meanwhile: no money can move
            raise AttemptConflict(code="attempt_closed")
        if sane:
            locked.paypal_order_id = created.id
            locked.last_paypal_status = created.status
            locked.save(update_fields=["paypal_order_id", "last_paypal_status"])
            _audit("payments.order_created", locked, paypal_order=created.id)
        else:
            release_attempt(locked, AttemptStatus.FAILED, "bad_create_response")
            _audit("payments.create_mismatch", locked, paypal_order=created.id)
    if not sane:  # raised after the commit, so the failed status sticks
        raise ServiceUnavailable
    return created.id


def _fail_unstarted(attempt_id: int) -> None:
    """The create call failed: close the attempt so the buyer can retry at once (instead of
    waiting out `CREATE_GRACE`). Safe even if PayPal did make the order: the browser never got
    its id, so nobody can approve it and no money can move on it."""
    with transaction.atomic():
        order_id = PaymentAttempt.objects.values_list("order_id", flat=True).get(pk=attempt_id)
        lock_order(order_id)
        locked = PaymentAttempt.objects.select_for_update().get(pk=attempt_id)
        if locked.status == AttemptStatus.CREATED and not locked.paypal_order_id:
            release_attempt(locked, AttemptStatus.FAILED, "create_failed")


# --- capture (§Pay step 3) ---------------------------------------------------------------------
def _capture_request_id(attempt: PaymentAttempt) -> uuid.UUID:
    return uuid.uuid5(attempt.public_id, f"capture-{attempt.capture_try}")


def _begin_capture(order: Order, attempt: PaymentAttempt, now: datetime) -> None:
    """Under both locks: a `created` attempt becomes `capturing` (in flight) with its request id.
    Raises AFTER persisting any void / expiry, so the caller must not roll those back: it calls
    this through `_guarded_begin`."""
    attempt.status = AttemptStatus.CAPTURING
    attempt.capture_started_at = now  # every try has its own timer and its own resume count
    attempt.check_count = 0
    attempt.capture_request_id = _capture_request_id(attempt)
    attempt.save(
        update_fields=["status", "capture_started_at", "check_count", "capture_request_id"]
    )
    _audit("payments.capture_started", attempt, request_id=str(attempt.capture_request_id))


def _state_result(order_id: int, attempt_id: int) -> CaptureResult:
    """The answer from the server state AFTER the write (the page never decides, S1)."""
    order = Order.objects.get(pk=order_id)
    attempt = PaymentAttempt.objects.get(pk=attempt_id)
    due = max(Decimal("0"), balance(order).balance)
    if attempt.status in OPEN_ATTEMPT_STATUSES:
        result = "pending"
    elif attempt.status != AttemptStatus.CAPTURED or order.needs_review:
        result = "review"
    else:
        result = "paid" if due <= 0 else "partly_paid"
    return CaptureResult(result, order.number, due)


def _prepare_capture(
    attempt_pk: int, order_id: int, access: Access | None
) -> tuple[CaptureResult | None, Exception | None, str]:
    """tx 1 of the capture. Returns (finished result | None, error to raise | None, the order's
    access hash). The error is raised by the caller AFTER this transaction commits, so a void
    or expiry that must stick is not rolled back."""
    now = timezone.now()
    error: Exception | None = None
    with transaction.atomic():
        order = lock_order(order_id)
        attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt_pk)
        access_hash = order.access_token_hash
        if access == Access.PAY and not (
            attempt.via_pay_token
            and _grant_may_pay(order, attempt.purpose)
            and order.pay_token_hash
            and order.pay_token_used_at is None
        ):
            raise OrderNotFound
        status = attempt.status
        if status == AttemptStatus.CREATED:
            if attempt.expires_at <= now:
                release_attempt(attempt, AttemptStatus.EXPIRED, "expired")
                error = AttemptConflict(code="expired")
            else:
                try:
                    amount = expected_amount(order, attempt.purpose, now, creating=False)
                except AttemptRefused as refused:
                    release_attempt(attempt, AttemptStatus.VOIDED, f"not_payable_{refused.code}")
                    error = refused
                else:
                    if amount != attempt.amount:
                        release_attempt(attempt, AttemptStatus.VOIDED, "amount_changed")
                        error = RestartRequired()
                    else:
                        _begin_capture(order, attempt, now)
        elif status in (AttemptStatus.CAPTURING, AttemptStatus.PENDING, AttemptStatus.CAPTURED):
            return _state_result(order_id, attempt_pk), None, access_hash  # no second call
        else:
            error = AttemptConflict(code="attempt_closed")  # voided / expired / declined / failed
    return None, error, access_hash


def capture_attempt(
    paypal_order_id: str,
    *,
    access: Access,
    session: SessionBase | None = None,
) -> CaptureResult:
    """The SDK's `onApprove` (S1: only the PayPal order id comes from the browser).

    tx 1 (`created` -> `capturing`, in flight) -> PayPal capture (one try) -> PayPal GET capture
    -> `gate.record_capture` (tx 2). A timeout leaves it `capturing` for the reconcile task. The
    whole request stays within `REQUEST_BUDGET`: the GET capture only gets what is left of it."""
    located = (
        PaymentAttempt.objects.filter(paypal_order_id=paypal_order_id)
        .values_list("pk", "order_id")
        .first()
    )
    if located is None:
        raise OrderNotFound
    attempt_pk, order_id = located
    done, error, hash_before = _prepare_capture(attempt_pk, order_id, access)
    if error is not None:
        raise error
    if done is not None:
        return done
    return _run_capture(attempt_pk, access=access, session=session, hash_before=hash_before)


def resume_capture(attempt_id: int, *, deadline: float | None = None) -> CaptureResult | None:
    """For reconcile (WP4): finish a `capturing` attempt, or a `created` one PayPal shows
    APPROVED, with the SAME request id (two-phase, no lock across HTTP). None when there is
    nothing to resume (wrong state, expired). `deadline`: see `_handle_order`."""
    order_id = (
        PaymentAttempt.objects.filter(pk=attempt_id).values_list("order_id", flat=True).first()
    )
    if order_id is None:
        return None
    now = timezone.now()
    with transaction.atomic():
        order = lock_order(order_id)
        attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt_id)
        if attempt.status == AttemptStatus.CREATED:
            if attempt.expires_at <= now or not attempt.paypal_order_id:
                return None
            try:
                amount = expected_amount(order, attempt.purpose, now, creating=False)
            except AttemptRefused:
                return None
            if amount != attempt.amount:
                return None
            _begin_capture(order, attempt, now)
        elif attempt.status != AttemptStatus.CAPTURING or not attempt.paypal_order_id:
            return None
        elif (
            attempt.capture_started_at is not None
            and now - attempt.capture_started_at < CAPTURE_GRACE
        ):
            return None  # the browser's own capture request may still be running: do not race it
        hash_before = order.access_token_hash
    return _run_capture(
        attempt_id, access=None, session=None, hash_before=hash_before, deadline=deadline
    )


def _run_capture(
    attempt_pk: int,
    *,
    access: Access | None,
    session: SessionBase | None,
    hash_before: str,
    deadline: float | None = None,
) -> CaptureResult:
    attempt = PaymentAttempt.objects.get(pk=attempt_pk)
    client = get_paypal_client()
    if deadline is None:
        deadline = _monotonic() + REQUEST_BUDGET
    paypal_order_id = attempt.paypal_order_id or ""
    try:
        response = client.capture_order(paypal_order_id, request_id=str(attempt.capture_request_id))
        _audit("payments.capture_called", attempt, paypal_status=response.status)
    except Declined as exc:
        _audit_error("payments.capture_declined", attempt, exc)
        instrument = exc.issue == INSTRUMENT_DECLINED
        _after_decline(attempt_pk, instrument=instrument)
        raise PaymentDeclined(restart=instrument) from exc
    except NotApproved as exc:
        _audit_error("payments.capture_not_approved", attempt, exc)
        _back_to_created(attempt_pk, "not_approved")
        raise AttemptConflict(code="not_approved") from exc
    except AlreadyCaptured as exc:
        # No extra PayPal call in this request: reconcile GETs the order and finishes it.
        _audit_error("payments.capture_already_done", attempt, exc)
        return _state_result(attempt.order_id, attempt_pk)
    except PayPalError as exc:  # timeout / 5xx / anything unknown: stays `capturing`
        _audit_error("payments.capture_unknown", attempt, exc)
        return _state_result(attempt.order_id, attempt_pk)
    return _handle_order(
        attempt_pk,
        response,
        access=access,
        session=session,
        hash_before=hash_before,
        deadline=deadline,
    )


def finish_from_order(attempt_id: int) -> CaptureResult | None:
    """For reconcile: GET the PayPal order and, when it holds a capture, run it through the gate
    (a browser closed after approval, `ORDER_ALREADY_CAPTURED`, a capture made outside us).
    None when PayPal shows no capture yet."""
    attempt = PaymentAttempt.objects.filter(pk=attempt_id).first()
    if attempt is None or not attempt.paypal_order_id:
        return None
    try:
        response = get_paypal_client().get_order(attempt.paypal_order_id)
    except PayPalError as exc:
        _audit_error("payments.get_order_failed", attempt, exc)
        return None
    if not response.captures:
        return None
    return _handle_order(
        attempt_id, response, access=None, session=None, hash_before=_access_hash(attempt)
    )


def finish_order(attempt_id: int, response: PayPalOrder, *, deadline: float) -> CaptureResult:
    """`finish_from_order` for a caller that fetched the order itself and has a deadline."""
    attempt = PaymentAttempt.objects.get(pk=attempt_id)
    return _handle_order(
        attempt_id,
        response,
        access=None,
        session=None,
        hash_before=_access_hash(attempt),
        deadline=deadline,
    )


def _access_hash(attempt: PaymentAttempt) -> str:
    return Order.objects.values_list("access_token_hash", flat=True).get(pk=attempt.order_id)


def _handle_order(
    attempt_pk: int,
    response: PayPalOrder,
    *,
    access: Access | None,
    session: SessionBase | None,
    hash_before: str,
    deadline: float | None = None,
) -> CaptureResult:
    """From a PayPal order that holds a capture: take the capture ID only, GET the capture by id
    and give THAT to the gate (S2: the capture-call body is never gate input).

    `deadline` (monotonic) is the end of a web request's budget: with less than `MIN_GET_BUDGET`
    left the GET is skipped and the answer is `pending` (reconcile finishes it); otherwise the
    GET may take at most what is left."""
    attempt = PaymentAttempt.objects.get(pk=attempt_pk)
    if not response.captures:
        return _state_result(attempt.order_id, attempt_pk)
    listed = next((c for c in response.captures if c.status == "COMPLETED"), response.captures[0])
    left: float | None = None
    if deadline is not None:
        left = deadline - _monotonic()
        if left < MIN_GET_BUDGET:
            _audit("payments.get_capture_skipped", attempt, left=round(left, 1))
            return _state_result(attempt.order_id, attempt_pk)
    try:
        capture: PayPalCapture = get_paypal_client().get_capture(listed.id, timeout=left)
    except PayPalError as exc:
        _audit_error("payments.get_capture_failed", attempt, exc)
        return _state_result(attempt.order_id, attempt_pk)
    outcome = gate.record_capture(capture, attempt=attempt)
    _audit(
        "payments.gate_outcome",
        attempt,
        verdict=outcome.verdict.value,
        capture=capture.id,
        flagged=outcome.flagged,
    )
    verdict = gate.Verdict
    if outcome.verdict == verdict.DECLINED:
        raise PaymentDeclined(restart=False)
    if outcome.verdict in (verdict.RECORDED, verdict.DUPLICATE, verdict.PENDING):
        _after_money(attempt, access=access, session=session, hash_before=hash_before)
    result = _state_result(attempt.order_id, attempt_pk)
    if outcome.verdict not in (verdict.RECORDED, verdict.DUPLICATE, verdict.PENDING):
        return CaptureResult("review", result.order_number, result.balance_due)
    return result


def _after_money(
    attempt: PaymentAttempt,
    *,
    access: Access | None,
    session: SessionBase | None,
    hash_before: str,
) -> None:
    """A capture exists: a pay token is spent; a session VIEW grant follows a rotated token (A11).
    A pay grant is never upgraded."""
    if access == Access.PAY or attempt.via_pay_token:
        pay_token.mark_pay_token_used(attempt.order_id)
    if access == Access.VIEW and session is not None:
        order = Order.objects.only("access_token_hash").get(pk=attempt.order_id)
        if order.access_token_hash and order.access_token_hash != hash_before:
            tokens.set_grant(session, attempt.order_id, order.access_token_hash)


# --- leaving `capturing` without money ---------------------------------------------------------
def _locked_capturing(attempt_pk: int) -> tuple[Order, PaymentAttempt]:
    order_id = PaymentAttempt.objects.values_list("order_id", flat=True).get(pk=attempt_pk)
    order = lock_order(order_id)
    return order, PaymentAttempt.objects.select_for_update().get(pk=attempt_pk)


def _back_to_created(attempt_pk: int, reason: str) -> None:
    with transaction.atomic():
        _, attempt = _locked_capturing(attempt_pk)
        if attempt.status == AttemptStatus.CAPTURING:
            release_attempt(
                attempt,
                AttemptStatus.CREATED,
                reason,
                capture_try=attempt.capture_try + 1,
                capture_started_at=timezone.now(),  # the "touched" stamp
                check_count=0,
            )  # a definite refusal: the next capture gets a new request id and a new timer


def _after_decline(attempt_pk: int, *, instrument: bool) -> None:
    """INSTRUMENT_DECLINED: back to `created` with a new capture try (a new request id). Any
    other definite decline closes the attempt as `declined`. Both re-fire the ledger hook."""
    with transaction.atomic():
        _, attempt = _locked_capturing(attempt_pk)
        if attempt.status != AttemptStatus.CAPTURING:
            return
        if instrument:
            release_attempt(
                attempt,
                AttemptStatus.CREATED,
                "instrument_declined",
                capture_try=attempt.capture_try + 1,
                capture_started_at=timezone.now(),  # the "touched" stamp
                check_count=0,
            )
        else:
            release_attempt(attempt, AttemptStatus.DECLINED, "capture_declined")
