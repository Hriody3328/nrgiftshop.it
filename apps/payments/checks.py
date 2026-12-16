"""Django system checks and the go-live check of the payments app (S13, F11, A17).

The checks read settings only: no HTTP and no secret in any message.
"""

import hashlib
from typing import Any

from django.conf import settings
from django.core.checks import Error, Tags, register

from apps.core import tick_registry

from .models import PayPalCheck

VALID_MODES = ("sandbox", "live")
KEY_SETTINGS = (
    "PAYPAL_MODE",
    "PAYPAL_CLIENT_ID",
    "PAYPAL_CLIENT_SECRET",
    "PAYPAL_MERCHANT_ID",
    "PAYPAL_WEBHOOK_ID",
)
SUMMARY_TASK = "payments_staff_summary"
WEBHOOK_PATH = "/payments/paypal/webhook/"
# Every event type plan-006 handles (apps/payments/services/webhooks.py); DECLINED is an alias.
REQUIRED_EVENT_TYPES = (
    "PAYMENT.CAPTURE.COMPLETED",
    "PAYMENT.CAPTURE.PENDING",
    "PAYMENT.CAPTURE.DENIED",
    "PAYMENT.CAPTURE.REFUNDED",
    "PAYMENT.CAPTURE.REVERSED",
    "PAYMENT.REFUND.PENDING",
    "PAYMENT.REFUND.FAILED",
    "CUSTOMER.DISPUTE.CREATED",
    "CUSTOMER.DISPUTE.UPDATED",
    "CUSTOMER.DISPUTE.RESOLVED",
)


def value(name: str) -> str:
    return str(getattr(settings, name, "") or "")


def client_id_hash(client_id: str | None = None) -> str:
    """sha256 of the client id: the only form in which it is stored."""
    raw = value("PAYPAL_CLIENT_ID") if client_id is None else client_id
    return hashlib.sha256(raw.encode()).hexdigest()


def merchant_id_hash(merchant_id: str | None = None) -> str:
    raw = value("PAYPAL_MERCHANT_ID") if merchant_id is None else merchant_id
    return hashlib.sha256(raw.encode()).hexdigest()


def keys_set() -> bool:
    return all(value(name) for name in KEY_SETTINGS)


@register(Tags.security)
def check_paypal_settings(app_configs: Any, **kwargs: Any) -> list[Error]:
    errors: list[Error] = []
    mode = value("PAYPAL_MODE")
    if mode and mode not in VALID_MODES:
        errors.append(
            Error(
                f"PAYPAL_MODE must be empty, 'sandbox' or 'live' (got {mode!r}).",
                id="payments.E001",
            )
        )
    present = [name for name in KEY_SETTINGS if value(name)]
    if present and len(present) != len(KEY_SETTINGS):
        missing = [name for name in KEY_SETTINGS if not value(name)]
        errors.append(
            Error(
                "The PayPal settings are partly set; missing: " + ", ".join(missing) + ".",
                hint="Set all five PayPal settings or none of them.",
                id="payments.E002",
            )
        )
    if getattr(settings, "PAYPAL_CLIENT", "").endswith("FakePayPalClient") and not getattr(
        settings, "PAYPAL_FAKE_ALLOWED", False
    ):
        errors.append(
            Error(
                "PAYPAL_CLIENT is the fake client outside the test settings.",
                id="payments.E003",
            )
        )
    return errors


def has_passing_check() -> bool:
    """A17: the newest run made for exactly the current mode, client id, webhook id and merchant
    id must have passed (any key change invalidates older runs; a newer failed run reopens the
    gap)."""
    latest = (
        PayPalCheck.objects.filter(
            mode=value("PAYPAL_MODE"),
            client_id_hash=client_id_hash(),
            webhook_id=value("PAYPAL_WEBHOOK_ID"),
            merchant_id_hash=merchant_id_hash(),
        )
        .order_by("-checked_at", "-id")
        .first()
    )
    return latest is not None and latest.ok


def go_live_gaps() -> list[str]:
    """What payments still lacks before the checkout may open (registered in `ready()`)."""
    gaps: list[str] = []
    if not keys_set() or value("PAYPAL_MODE") not in VALID_MODES:
        gaps.append("PayPal keys are not set")
    if value("PAYPAL_MODE") != "live":
        gaps.append("PayPal mode is not live")
    if not has_passing_check():
        gaps.append("no passing paypal_check for the current PayPal settings")
    if tick_registry.get_task(SUMMARY_TASK) is None:
        gaps.append("the payments_staff_summary task is not registered")
    return gaps
