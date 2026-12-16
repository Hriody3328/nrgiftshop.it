from django.conf import settings
from django.utils.module_loading import import_string

from .protocol import (
    AlreadyCaptured,
    Declined,
    InvalidAmount,
    InvalidResponse,
    NotApproved,
    NotConfigured,
    NotFound,
    PayPalCapture,
    PayPalClient,
    PayPalError,
    PayPalOrder,
    PayPalRefund,
    PayPalWebhook,
    ServerError,
    Timeout,
)

__all__ = [
    "AlreadyCaptured",
    "Declined",
    "InvalidAmount",
    "InvalidResponse",
    "NotApproved",
    "NotConfigured",
    "NotFound",
    "PayPalCapture",
    "PayPalClient",
    "PayPalError",
    "PayPalOrder",
    "PayPalRefund",
    "PayPalWebhook",
    "ServerError",
    "Timeout",
    "get_paypal_client",
    "is_configured",
]

DEFAULT_CLIENT = "integrations.paypal.client.HttpPayPalClient"


def _client_class() -> type:
    return import_string(getattr(settings, "PAYPAL_CLIENT", DEFAULT_CLIENT))


def get_paypal_client() -> PayPalClient:
    """Client chosen by settings.PAYPAL_CLIENT (the HTTP one raises NotConfigured without keys)."""
    client: PayPalClient = _client_class()()
    return client


def is_configured() -> bool:
    """True when get_paypal_client() would work (the fake always does)."""
    return bool(getattr(_client_class(), "is_configured", lambda: True)())
