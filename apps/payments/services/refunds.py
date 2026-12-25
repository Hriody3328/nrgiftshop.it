"""Owner refunds through PayPal (plan-006 §Refund, S15-S17, A3, A7, A8, A13).

Two-phase like every PayPal flow here: tx 1 under the Order lock inserts a `RefundAttempt`
(`pending`, request id saved BEFORE the call) -> HTTP refund (one try) -> HTTP GET refund ->
`gate.record_refund` (tx 2: the row and its credit). No HTTP happens under a DB lock.

A timeout leaves the attempt `pending` (in flight, so a cancel waits). Reconcile repeats the call
with the SAME request id, but only inside the idempotency window: after it a repeat could refund
twice, so the attempt becomes `unknown` and the owner checks PayPal (A8). A matching webhook still
finishes it by `custom_id` (A7).

The read helpers (`refundable`, `refund_choices`) live here because `apps/payments/selectors.py`
belongs to WP6.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import User
from apps.audit.services import log_activity
from apps.orders.emails import portal_order_url
from apps.orders.errors import Msg, PaymentRefused, ValidationFailed
from apps.orders.models import MoneyFormKey, Order, OrderStatus, Payment, PaymentKind
from apps.orders.selectors import balance
from apps.orders.services._common import Actor, forbid_own_order, fresh_actor, lock_order
from apps.orders.services.ledger import check_expected, parse_amount, use_form_key
from apps.orders.services.returns_refund import claim_paypal_part
from apps.orders.tokens import LATE_REFUND_STATUSES
from integrations.paypal import NotConfigured, PayPalError, get_paypal_client
from integrations.paypal.protocol import valid_id

from ..hooks import release_refund_attempt
from ..models import RefundAttempt, RefundReason, RefundStatus
from . import alerts, gate

logger = logging.getLogger(__name__)

# PAYPAL-ASSUMPTION: A8. PayPal replays the stored answer for a repeated PayPal-Request-Id for at
# least this long; the sandbox run must confirm it. Past it a repeat could refund a second time.
PAYPAL_REFUND_IDEMPOTENCY_WINDOW = timedelta(hours=1)

EUR = "EUR"
ZERO = Decimal("0")
# `dashboard` is only ever written by the gate for a refund made in the PayPal dashboard.
ASSIGNABLE_REASONS = tuple(r.value for r in RefundReason if r != RefundReason.DASHBOARD)
# Reasons the portal may offer: `return` is the plan-012 service API only.
PORTAL_REASONS = tuple(r for r in ASSIGNABLE_REASONS if r != RefundReason.RETURN)
LATE_STATUSES = LATE_REFUND_STATUSES  # one tuple with the manual `late` code (orders.tokens)
NOTE_MAX = 255
# PAYPAL-ASSUMPTION: these issues (any 4xx) say PayPal refused BEFORE refunding anything, so the
# attempt may close as `failed`. The sandbox run must confirm the list. Every other 4xx (401, 408,
# 409 / 422 duplicate-or-in-progress answers, 429, anything unclear) leaves the attempt `pending`:
# the refund may have happened, and only a repeat with the same request id can tell.
DEFINITE_REFUSAL_ISSUES = frozenset(
    {
        "REFUND_AMOUNT_EXCEEDED",
        "CAPTURE_FULLY_REFUNDED",
        "PERMISSION_DENIED",
        "REFUND_NOT_ALLOWED",
        "REFUND_TIME_LIMIT_EXCEEDED",
        "INVALID_CURRENCY_CODE",
        "CURRENCY_MISMATCH",
    }
)
DEFINITE_HTTP = frozenset({400, 404})  # validation / unknown capture: nothing was refunded


# --- reads -------------------------------------------------------------------------------------
def _sum(qs) -> Decimal:  # type: ignore[no-untyped-def]
    return qs.aggregate(s=Sum("amount"))["s"] or ZERO


def refundable(capture_payment: Payment | int) -> Decimal:
    """capture amount - refund rows - reversal rows on it - pending / unknown refund attempts on
    it (S16)."""
    pk = capture_payment if isinstance(capture_payment, int) else capture_payment.pk
    capture = Payment.objects.get(pk=pk)
    taken = _sum(
        Payment.objects.filter(
            related_payment_id=pk, kind__in=[PaymentKind.REFUND, PaymentKind.REVERSAL]
        )
    )
    # `unknown` attempts hold their amount too: the refund may have happened (S16). The owner
    # frees it with `release_unknown_refund` after checking the PayPal dashboard.
    held = _sum(
        RefundAttempt.objects.filter(
            capture_id=pk, status__in=[RefundStatus.PENDING, RefundStatus.UNKNOWN]
        )
    )
    return max(ZERO, capture.amount - taken - held)


def _reason_limits(order: Order) -> dict[str, Decimal]:
    """The most each reason may refund on this order right now (A13), before the per-capture cap.
    `late` and the status reasons are bounded by the money still held; `correction` by the
    overpayment minus pending refunds that will carry no credit."""
    b = balance(order)
    # pending AND unknown attempts hold their amount (S16): an unknown refund may have happened
    pending = RefundAttempt.objects.filter(
        order_id=order.pk, status__in=[RefundStatus.PENDING, RefundStatus.UNKNOWN]
    )
    pending_all = _sum(pending)
    pending_no_credit = _sum(pending.filter(reason=RefundReason.CORRECTION))
    paid_room = max(ZERO, b.paid - pending_all)
    over_room = max(ZERO, -b.balance - pending_no_credit)
    return {
        RefundReason.CANCEL: paid_room if order.status == OrderStatus.CANCELLING else ZERO,
        RefundReason.REFUSED: paid_room if order.status == OrderStatus.DELIVERY_REFUSED else ZERO,
        RefundReason.LATE: paid_room if order.status in LATE_STATUSES else ZERO,
        RefundReason.CORRECTION: over_room,
        RefundReason.RETURN: paid_room,
    }


@dataclass(frozen=True)
class RefundChoice:
    capture: Payment
    refundable: Decimal
    limits: dict[str, Decimal]  # reason -> the most that can be refunded now (> 0 only)

    @property
    def reasons(self) -> tuple[str, ...]:
        return tuple(self.limits)


def refund_choices(order: Order) -> list[RefundChoice]:
    """For the portal: per PayPal capture of the order, what is refundable and under which
    reasons (and up to how much) a refund is allowed now. `return` is never offered here. A read
    without a lock: `start_refund` checks everything again under the lock."""
    fresh = Order.objects.get(pk=order.pk)
    limits = _reason_limits(fresh)
    choices: list[RefundChoice] = []
    for capture in _paypal_captures(fresh):
        room = refundable(capture)
        per_reason = {
            reason: min(room, limits[reason])
            for reason in PORTAL_REASONS
            if min(room, limits[reason]) > 0
        }
        choices.append(RefundChoice(capture=capture, refundable=room, limits=per_reason))
    return choices


def _paypal_captures(order: Order) -> list[Payment]:
    return list(
        Payment.objects.filter(
            order_id=order.pk,
            kind=PaymentKind.PAYMENT,
            method="paypal",
            paypal_capture_id__isnull=False,
        ).order_by("id")
    )


def _audit(action: str, attempt: RefundAttempt, actor: User | None = None, **data: object) -> None:
    log_activity(
        action,
        actor=actor,
        object_type="payments.refundattempt",
        object_id=attempt.pk,
        data={"order_id": attempt.order_id, "reason": attempt.reason, **data},
    )


def _audit_error(action: str, attempt: RefundAttempt, exc: PayPalError) -> None:
    _audit(
        action,
        attempt,
        error=type(exc).__name__,
        debug_id=exc.debug_id,
        issue=exc.issue,
        http=exc.status_code,
    )


# --- start (tx 1) ------------------------------------------------------------------------------
def start_refund(
    order: Order,
    capture_payment: Payment | int,
    amount: Decimal,
    reason: str,
    *,
    actor: Actor,
    note: str = "",
    expected_balance: Decimal | None = None,
    expected_paid: Decimal | None = None,
    expected_row_left: Decimal | None = None,
    form_key: UUID | None = None,
    return_part_id: int | None = None,
) -> RefundAttempt:
    """Owner only (the portal view re-authenticates). tx 1: rules and the pending attempt; then
    the PayPal call, the re-fetch and the gate. `note` is the owner's message to the payer
    (`note_to_payer`, at most 255 characters); empty -> "NR Gift Shop <order number>".
    Returns the attempt in its state afterwards: `completed`, `failed`, or still `pending`
    (timeout / PayPal still processing).

    Raises `PermissionDeniedError` (not the owner), `ValidationFailed` (bad amount or reason),
    `PaymentRefused` (not a PayPal capture of this order, over the refundable amount, or the
    reason does not fit the order now).

    Money-panel guards (plan-008 R1, S04): the portal passes all four of `expected_balance`,
    `expected_paid`, `expected_row_left` (= `refundable(capture)` as shown) and the one-time
    `form_key`. Under the order lock they are compared with the live values (`StaleOrder` on a
    mismatch) and the key is inserted as `MoneyFormKey(paypal_refund)` in THIS transaction, the
    one that records the refund intent, so it lands before any PayPal call; a second use raises
    `StaleOrder("This was already done.")` and nothing is sent. Service callers without a form
    (the plan-012 return flow) pass none of them; passing only some is a programming error.

    `return_part_id` (plan-012) is required with reason `return` and refused with any other: the
    refund part is claimed in tx 1 (`PaymentInFlight` when it already has a live attempt)."""
    guards = (expected_balance, expected_paid, expected_row_left, form_key)
    guarded = all(g is not None for g in guards)
    if not guarded and any(g is not None for g in guards):
        raise ValueError("pass all four money-panel guards or none")
    value = parse_amount(amount)
    text = " ".join(note.split())[:NOTE_MAX]
    if reason not in ASSIGNABLE_REASONS or (reason == RefundReason.RETURN) != (
        return_part_id is not None
    ):
        raise ValidationFailed(
            errors={"reason": [Msg(gettext_noop("Choose a valid refund reason."))]}
        )
    capture_id = capture_payment if isinstance(capture_payment, int) else capture_payment.pk
    with transaction.atomic():
        locked = lock_order(order.pk)
        who = fresh_actor(actor, owner_only=True, what="A refund")
        forbid_own_order(locked, who)
        if return_part_id is not None:  # the return and its part come before the Payment rows
            claim_paypal_part(locked, return_part_id, capture_id=capture_id, amount=value)
        # Order first, then its Payment rows, then its refund attempts (lock order, V25).
        list(Payment.objects.select_for_update().filter(order=locked))
        list(RefundAttempt.objects.select_for_update().filter(order=locked))
        capture = next((p for p in _paypal_captures(locked) if p.pk == capture_id), None)
        if capture is None:
            raise PaymentRefused(
                Msg(gettext_noop("Only a PayPal payment of this order can be refunded."))
            )
        if form_key is not None:  # `guarded`: all four are set
            live = balance(locked)
            check_expected(
                balance=(expected_balance, live.balance),
                paid=(expected_paid, live.paid),
                row_left=(expected_row_left, refundable(capture)),
            )
            use_form_key(locked, form_key, MoneyFormKey.Action.PAYPAL_REFUND)
        allowed = _reason_limits(locked)[reason]
        if allowed <= 0:
            raise PaymentRefused(
                Msg(gettext_noop("This refund reason does not fit the order now."))
            )
        if value > min(allowed, refundable(capture)):
            raise PaymentRefused(Msg(gettext_noop("The amount is more than can be refunded.")))
        attempt = RefundAttempt.objects.create(
            order=locked,
            capture=capture,
            amount=value,
            reason=reason,
            return_part_id=return_part_id,
            initiated_by=who if isinstance(who, User) else None,
            request_id=uuid.uuid4(),
        )
        _audit(
            "payments.refund_started",
            attempt,
            who if isinstance(who, User) else None,
            amount=str(value),
            note=text,  # kept so a repeated call (same request id) sends the same note
            **({"form_key": str(form_key)} if form_key is not None else {}),
        )
    return _call_refund(attempt.pk)


# --- the PayPal call and what follows ----------------------------------------------------------
def _call_refund(attempt_id: int) -> RefundAttempt:
    """POST the refund (one try, same request id every time), then GET it and run the gate."""
    attempt = RefundAttempt.objects.select_related("capture").get(pk=attempt_id)
    if attempt.status != RefundStatus.PENDING:
        return attempt
    if attempt.paypal_refund_id:
        return finish_refund(attempt_id)
    RefundAttempt.objects.filter(pk=attempt.pk, first_call_at__isnull=True).update(
        first_call_at=timezone.now()
    )
    try:
        client = get_paypal_client()
        created = client.refund_capture(
            attempt.capture.paypal_capture_id or "",
            amount=attempt.amount,
            currency=EUR,
            custom_id=str(attempt.request_id),
            note_to_payer=_note_for(attempt),
            request_id=str(attempt.request_id),
        )
    except PayPalError as exc:
        return _after_call_error(attempt, exc)
    _audit("payments.refund_called", attempt, paypal_status=created.status)
    return _fetch_and_record(attempt, created.id)


def _note_for(attempt: RefundAttempt) -> str:
    """The owner's note saved with the audit row of `start_refund`, else the default text."""
    from apps.audit.models import ActivityLog

    row = (
        ActivityLog.objects.filter(
            action="payments.refund_started",
            object_type="payments.refundattempt",
            object_id=str(attempt.pk),
        )
        .order_by("id")
        .first()
    )
    note = row.data.get("note") if row is not None else ""
    return note if isinstance(note, str) and note else f"NR Gift Shop {attempt.order.number}"


def _is_definite_refusal(exc: PayPalError) -> bool:
    if isinstance(exc, NotConfigured):
        return True
    status = exc.status_code
    if status is None or not 400 <= status < 500:
        return False  # timeout, 5xx, no answer: unknown
    return status in DEFINITE_HTTP or exc.issue in DEFINITE_REFUSAL_ISSUES


def _after_call_error(attempt: RefundAttempt, exc: PayPalError) -> RefundAttempt:
    """Only a definite refusal (see `DEFINITE_REFUSAL_ISSUES`, or no keys) closes the attempt as
    `failed`; a timeout, 5xx, 409 / 422 duplicate-or-in-progress answer, or any unclear 4xx
    leaves it `pending` for reconcile (S15): the refund may exist, and a failed attempt would
    drop it."""
    _audit_error("payments.refund_call_failed", attempt, exc)
    if _is_definite_refusal(exc) and attempt.first_call_at is not None:
        # A retry: the FIRST call's outcome is unknown, so this refusal ("fully refunded", ...)
        # may be the answer to a refund that did happen. Never close it as `failed`.
        return give_up(attempt.pk, reason="retry_refused")
    if _is_definite_refusal(exc):
        text = (exc.issue or exc.name or type(exc).__name__)[:200]
        with transaction.atomic():
            order = lock_order(attempt.order_id)
            locked = RefundAttempt.objects.select_for_update().get(pk=attempt.pk)
            if locked.status == RefundStatus.PENDING and locked.paypal_refund_id is None:
                release_refund_attempt(locked, RefundStatus.FAILED, f"paypal_{text}")
                alerts.alert(
                    f"paypal-refund-failed-{locked.pk}",
                    "PayPal refund failed",
                    f"A refund of {locked.amount} EUR was refused by PayPal ({text}).",
                    portal_order_url(order),
                )
    return RefundAttempt.objects.get(pk=attempt.pk)


def _fetch_and_record(attempt: RefundAttempt, refund_id: str) -> RefundAttempt:
    """GET the refund by id (S2) and give THAT to the gate. If the GET fails, remember the id so
    reconcile finishes it with a plain GET (never a second refund call)."""
    try:
        refund = get_paypal_client().get_refund(refund_id)
    except PayPalError as exc:
        _audit_error("payments.get_refund_failed", attempt, exc)
        _remember_refund_id(attempt.pk, refund_id)
        return RefundAttempt.objects.get(pk=attempt.pk)
    outcome = gate.record_refund(attempt.pk, refund)
    _audit("payments.refund_outcome", attempt, verdict=outcome.verdict.value, refund=refund.id)
    return RefundAttempt.objects.get(pk=attempt.pk)


def _remember_refund_id(attempt_id: int, refund_id: str) -> None:
    if not valid_id(refund_id):
        return
    order_id = RefundAttempt.objects.values_list("order_id", flat=True).get(pk=attempt_id)
    with transaction.atomic():
        lock_order(order_id)
        locked = RefundAttempt.objects.select_for_update().get(pk=attempt_id)
        if locked.status == RefundStatus.PENDING and locked.paypal_refund_id is None:
            locked.paypal_refund_id = refund_id
            locked.save(update_fields=["paypal_refund_id"])


def finish_refund(attempt_id: int) -> RefundAttempt:
    """A pending attempt that knows its PayPal refund id: GET it and run the gate (no new
    refund call). Used by reconcile and by the webhook processor."""
    attempt = RefundAttempt.objects.select_related("capture").get(pk=attempt_id)
    if attempt.status != RefundStatus.PENDING or not attempt.paypal_refund_id:
        return attempt
    return _fetch_and_record(attempt, attempt.paypal_refund_id)


def retry_refund(attempt_id: int, *, now: datetime | None = None) -> RefundAttempt:
    """For reconcile. With a refund id -> GET and gate. Without one: repeat the refund call with
    the SAME request id while still inside the idempotency window (counted from the first call);
    after it, `unknown` + owner alert and NO second call (A8)."""
    attempt = RefundAttempt.objects.select_related("capture").get(pk=attempt_id)
    if attempt.status != RefundStatus.PENDING:
        return attempt
    if attempt.paypal_refund_id:
        return finish_refund(attempt_id)
    moment = now or timezone.now()
    if (
        attempt.first_call_at is not None
        and moment - attempt.first_call_at > PAYPAL_REFUND_IDEMPOTENCY_WINDOW
    ):
        return give_up(attempt_id)
    return _call_refund(attempt_id)


def give_up(attempt_id: int, *, reason: str = "window_passed") -> RefundAttempt:
    """The outcome is unknown and a repeat could double the refund: close it as `unknown` and
    tell the owner to check the PayPal dashboard. A webhook with our `custom_id` can still finish
    it later."""
    order_id = RefundAttempt.objects.values_list("order_id", flat=True).get(pk=attempt_id)
    with transaction.atomic():
        order = lock_order(order_id)
        locked = RefundAttempt.objects.select_for_update().get(pk=attempt_id)
        if locked.status == RefundStatus.PENDING and locked.paypal_refund_id is None:
            release_refund_attempt(locked, RefundStatus.UNKNOWN, reason)
            alerts.alert(
                f"paypal-refund-unknown-{locked.pk}",
                "PayPal refund outcome unknown",
                f"Order {order.number}: a refund of {locked.amount} EUR got no answer from "
                "PayPal. Check the PayPal dashboard before refunding again.",
                portal_order_url(order),
            )
    return RefundAttempt.objects.get(pk=attempt_id)


def release_unknown_refund(refund_attempt_id: int, *, actor: Actor) -> RefundAttempt:
    """Owner only. The owner looked in the PayPal dashboard and the refund did NOT happen: the
    `unknown` attempt becomes `failed` (its amount is free again, a waiting cancel proceeds) and
    the owner may refund again. A webhook / GET that later shows the refund COMPLETED is still
    booked by the gate (flagged `refund_after_failed`).

    Raises `PermissionDeniedError` (not the owner) and `PaymentRefused` (not an unknown refund)."""
    order_id = RefundAttempt.objects.values_list("order_id", flat=True).get(pk=refund_attempt_id)
    with transaction.atomic():
        order = lock_order(order_id)
        who = fresh_actor(actor, owner_only=True, what="Releasing an unknown refund")
        forbid_own_order(order, who)
        locked = RefundAttempt.objects.select_for_update().get(pk=refund_attempt_id)
        if locked.status != RefundStatus.UNKNOWN:
            raise PaymentRefused(
                Msg(gettext_noop("Only a refund with an unknown outcome can be released."))
            )
        if locked.paypal_refund_id:  # PayPal knows a refund id: it may exist, reconcile watches it
            raise PaymentRefused(
                Msg(gettext_noop("Only a refund with an unknown outcome can be released."))
            )
        release_refund_attempt(locked, RefundStatus.FAILED, "owner_released_unknown")
        _audit(
            "payments.refund_released",
            locked,
            who if isinstance(who, User) else None,
            amount=str(locked.amount),
        )
    return RefundAttempt.objects.get(pk=refund_attempt_id)
