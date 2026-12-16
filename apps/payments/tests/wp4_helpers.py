"""Builders for the WP4 tests: paid orders through the real services, refund and webhook
scripting on the fake PayPal client."""

import json
from datetime import datetime
from typing import Any

from django.utils import timezone

from apps.notify.models import NotificationOutbox
from apps.orders.models import Order, Payment
from apps.payments.models import PaymentAttempt, PayPalWebhookEvent
from apps.payments.services import attempts, webhooks
from apps.payments.services.attempts import Access
from apps.payments.tests.helpers import new_a, script_paid, start
from integrations.paypal.fake import FakePayPalClient, refund_json, webhook_event_json


def paid_a_order(
    stocked, capture_id: str = "CAP1", **kw: Any
) -> tuple[Order, Payment, PaymentAttempt]:
    """An option A order paid in full through create -> capture -> gate (Confirmed)."""
    order = new_a(stocked, **kw)
    att = start(order)
    script_paid(att, capture_id)
    attempts.capture_attempt(att.paypal_order_id, access=Access.VIEW)
    order.refresh_from_db()
    att.refresh_from_db()
    return order, Payment.objects.get(order=order, kind="payment"), att


def refund_answer(
    capture: Payment, amount: Any, *, status: str = "COMPLETED", rid: str = "REF1", **kw: Any
) -> dict[str, Any]:
    return refund_json(
        id=rid,
        capture_id=capture.paypal_capture_id or "",
        amount=f"{amount:.2f}",
        status=status,
        **kw,
    )


def script_refund(
    capture: Payment, amount: Any, *, status: str = "COMPLETED", rid: str = "REF1"
) -> None:
    """The refund call answers, then the re-fetch answers (both with the same refund)."""
    FakePayPalClient.script(
        "refund_capture", refund_answer(capture, amount, status=status, rid=rid)
    )
    FakePayPalClient.script("get_refund", refund_answer(capture, amount, status=status, rid=rid))


def alerts(text: str) -> int:
    return NotificationOutbox.objects.filter(context__message__icontains=text).count()


def alerts_titled(text: str) -> int:
    return NotificationOutbox.objects.filter(context__title__icontains=text).count()


# --- webhooks ----------------------------------------------------------------------------------
def hook_headers(when: datetime | None = None, **drop: Any) -> dict[str, str]:
    sent = (when or timezone.now()).strftime("%Y-%m-%dT%H:%M:%SZ")
    headers = {
        "PAYPAL-TRANSMISSION-ID": "tid-1",
        "PAYPAL-TRANSMISSION-TIME": sent,
        "PAYPAL-TRANSMISSION-SIG": "c2ln",
        "PAYPAL-CERT-URL": "https://api.sandbox.paypal.com/v1/notifications/certs/CERT-1",
        "PAYPAL-AUTH-ALGO": "SHA256withRSA",
    }
    for name in drop:
        headers.pop(name.replace("_", "-").upper(), None)
    return headers


def event_bytes(
    event_type: str,
    resource: dict[str, Any],
    event_id: str = "WH-1",
    resource_type: str = "capture",
) -> bytes:
    return json.dumps(
        webhook_event_json(event_type, resource, event_id=event_id, resource_type=resource_type)
    ).encode()


def deliver(
    event_type: str,
    resource: dict[str, Any],
    event_id: str = "WH-1",
    *,
    resource_type: str = "capture",
    verified: bool = True,
) -> None:
    FakePayPalClient.script("verify_webhook_signature", verified)
    webhooks.receive_event(
        raw_body=event_bytes(event_type, resource, event_id, resource_type),
        headers=hook_headers(),
        client_ip="203.0.113.7",
    )


def event(event_id: str = "WH-1") -> PayPalWebhookEvent:
    return PayPalWebhookEvent.objects.get(event_id=event_id)
