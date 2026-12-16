"""The payments privacy section (plan-007 §2.17, rank 20). It keeps the money trail whole: it
only blocks erasure while PayPal still owes an answer, and blanks payer data in processed
webhook bodies. Export lists the customer-visible attempt facts, never PayPal ids."""

from typing import Any

from apps.accounts.privacy import Subject, iso
from apps.orders.models import Payment
from apps.orders.privacy import subject_orders

from .models import (
    AttemptStatus,
    PaymentAttempt,
    PayPalWebhookEvent,
    RefundAttempt,
    RefundStatus,
    WebhookStatus,
)

RANK = 20


def _paypal_ids(order_ids: list[int]) -> set[str]:
    """Every capture, refund and PayPal-order id of the subject's orders."""
    ids: set[str] = set()
    for p in Payment.objects.filter(order_id__in=order_ids).values_list(
        "paypal_capture_id", "paypal_refund_id"
    ):
        ids.update(i for i in p if i)
    for a in PaymentAttempt.objects.filter(order_id__in=order_ids).values_list(
        "paypal_order_id", "paypal_capture_id"
    ):
        ids.update(i for i in a if i)
    ids.update(
        i
        for i in RefundAttempt.objects.filter(order_id__in=order_ids).values_list(
            "paypal_refund_id", flat=True
        )
        if i
    )
    return ids


def _order_ids(s: Subject) -> list[int]:
    """The ids the orders section captured under its locks. The orders section erases first
    (rank 10) and rewrites the email column the guest match uses, so a re-query here would miss
    unlinked guest orders. Without a capture (preview / export) the live query is right."""
    captured = s.captured.get("order_ids")
    if captured is not None:
        return list(captured)
    return list(subject_orders(s).values_list("pk", flat=True))


class PaymentsSection:
    key = "payments"
    rank = RANK

    def lock(self, s: Subject) -> None:
        """Nothing extra: webhooks and refunds take the Order row lock the orders section holds."""

    def blockers(self, s: Subject) -> list[str]:
        order_ids = _order_ids(s)
        found: list[str] = []
        if PaymentAttempt.objects.filter(
            order_id__in=order_ids, status=AttemptStatus.NEEDS_OWNER
        ).exists():
            found.append("payment_unresolved")
        # Never judged by `finished_at`: an `unknown` refund has it set but is still open.
        if RefundAttempt.objects.filter(
            order_id__in=order_ids, status__in=[RefundStatus.PENDING, RefundStatus.UNKNOWN]
        ).exists():
            found.append("refund_in_flight")
        ids = _paypal_ids(order_ids)
        if (
            ids
            and PayPalWebhookEvent.objects.filter(
                resource_id__in=ids,
                status__in=[WebhookStatus.RECEIVED, WebhookStatus.ERROR, WebhookStatus.FAILED],
            ).exists()
        ):
            found.append("webhook_pending")
        return found

    def export(self, s: Subject) -> dict[str, Any]:
        rows = PaymentAttempt.objects.filter(order_id__in=_order_ids(s)).select_related("order")
        return {
            "payment_attempts": [
                {
                    "order": a.order.number,
                    "purpose": a.purpose,
                    "amount": str(a.amount),
                    "currency": a.currency,
                    "status": a.status,
                    "created_at": iso(a.created_at),
                    "finished_at": iso(a.finished_at),
                }
                for a in rows.order_by("id")
            ]
        }

    def erase(self, s: Subject) -> dict[str, int]:
        order_ids = _order_ids(s)
        attempts = (
            PaymentAttempt.objects.filter(order_id__in=order_ids)
            .exclude(session_hash="")
            .update(session_hash="")
        )
        ids = _paypal_ids(order_ids)
        events = (
            PayPalWebhookEvent.objects.filter(
                resource_id__in=ids, status__in=[WebhookStatus.OK, WebhookStatus.IGNORED]
            ).update(raw_body=None, headers=None)
            if ids
            else 0
        )
        return {"attempts": attempts, "webhook_events": events}
