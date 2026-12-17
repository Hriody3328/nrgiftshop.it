"""Handlers that `apps.orders` calls through its hook registry (the caller holds the Order lock),
and the one helper that moves an attempt out of an in-flight state (S15, A3)."""

from collections.abc import Iterable

from django.utils import timezone

from apps.orders import hooks as order_hooks
from apps.orders.models import Order

from .models import (
    OPEN_ATTEMPT_STATUSES,
    AttemptStatus,
    PaymentAttempt,
    RefundAttempt,
    RefundStatus,
)


def has_payment_in_flight(order: Order) -> bool:
    """True while a capture is running or pending, or a refund is waiting for PayPal (S15)."""
    return (
        PaymentAttempt.objects.filter(
            order=order, status__in=[AttemptStatus.CAPTURING, AttemptStatus.PENDING]
        ).exists()
        or RefundAttempt.objects.filter(order=order, status=RefundStatus.PENDING).exists()
    )


def in_flight_order_ids(order_ids: Iterable[int]) -> set[int]:
    """`has_payment_in_flight` for many orders in ONE query (same rule): the ids with a capture
    running or pending, or a refund waiting for PayPal."""
    ids = list(order_ids)
    payments = (
        PaymentAttempt.objects.filter(
            order_id__in=ids, status__in=[AttemptStatus.CAPTURING, AttemptStatus.PENDING]
        )
        .order_by()
        .values_list("order_id", flat=True)
    )
    refunds = (
        RefundAttempt.objects.filter(order_id__in=ids, status=RefundStatus.PENDING)
        .order_by()
        .values_list("order_id", flat=True)
    )
    return set(payments.union(refunds).order_by())


# Registered here (this module is imported by `PaymentsConfig.ready`; `_add` ignores a repeat).
order_hooks.register_in_flight_ids(in_flight_order_ids)


def void_open_attempts(order: Order, reason: str) -> None:
    """Close the order's `created` attempts (nothing was approved yet). Never touches a
    `capturing` / `pending` one: those make the caller refuse before it gets here."""
    PaymentAttempt.objects.filter(order=order, status=AttemptStatus.CREATED).update(
        status=AttemptStatus.VOIDED, status_reason=reason[:100], finished_at=timezone.now()
    )


def release_attempt(
    attempt: PaymentAttempt, status: str, reason: str = "", **fields: object
) -> None:
    """Move a LOCKED attempt (Order lock held) to `status`, save it, then fire
    `on_ledger_changed` once more under the same lock so a cancel that waited for it can finish.
    Handlers are idempotent. `fields` are extra columns saved with the status."""
    attempt.status = status
    attempt.status_reason = reason[:100]
    if status not in OPEN_ATTEMPT_STATUSES:
        attempt.finished_at = timezone.now()
    for name, value in fields.items():
        setattr(attempt, name, value)
    attempt.save(update_fields=["status", "status_reason", "finished_at", *fields])
    order_hooks.fire_on_ledger_changed(Order.objects.get(pk=attempt.order_id))


def release_refund_attempt(
    refund_attempt: RefundAttempt, status: str, error_text: str = ""
) -> None:
    """Same for a LOCKED refund attempt leaving `pending` (failed / unknown)."""
    refund_attempt.status = status
    refund_attempt.error_text = error_text[:300]
    refund_attempt.finished_at = timezone.now()
    refund_attempt.save(update_fields=["status", "error_text", "finished_at"])
    order_hooks.fire_on_ledger_changed(Order.objects.get(pk=refund_attempt.order_id))
