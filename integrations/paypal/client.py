"""HTTP PayPal client (REST v2) on `requests`.

One HTTP request per method (the OAuth token fetch aside), no internal retries: retries belong to
tick tasks that reuse the same PayPal-Request-Id (R11). The OAuth token lives in process memory
only (S13, T54); it is never put in the Django cache or the DB.
"""

import json
import logging
import threading
import time
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import requests
from django.conf import settings

from .protocol import (
    AlreadyCaptured,
    Declined,
    InvalidResponse,
    NotApproved,
    NotConfigured,
    NotFound,
    PayPalCapture,
    PayPalError,
    PayPalOrder,
    PayPalRefund,
    PayPalWebhook,
    ServerError,
    Timeout,
    format_amount,
    parse_capture,
    parse_order,
    parse_refund,
    parse_webhook,
    valid_id,
)

logger = logging.getLogger("integrations.paypal")

BASE_URLS = {
    "sandbox": "https://api-m.sandbox.paypal.com",
    "live": "https://api-m.paypal.com",
}
CONNECT_TIMEOUT = 3
READ_TIMEOUT = 12  # (3, 12): at most 15 s for one call
TOTAL_BUDGET = 15
VERIFY_READ_TIMEOUT = 7  # (3, 7): webhook verification stays within 10 s
VERIFY_BUDGET = 10
TOKEN_READ_TIMEOUT = 5
TOKEN_SAFETY_SECONDS = 60

# PAYPAL-ASSUMPTION: these 422 issues are definite declines (no money moved, a new try is fine).
# Taken from PayPal's orders/payments error lists; the sandbox run must confirm the set.
DECLINE_ISSUES = frozenset(
    {
        "INSTRUMENT_DECLINED",
        "TRANSACTION_REFUSED",
        "PAYER_CANNOT_PAY",
        "PAYER_ACCOUNT_RESTRICTED",
        "PAYER_ACCOUNT_LOCKED_OR_CLOSED",
        "TRANSACTION_LIMIT_EXCEEDED",
        "CREDIT_CARD_REFUSED",
    }
)
NOT_FOUND_ISSUES = frozenset({"RESOURCE_NOT_FOUND", "INVALID_RESOURCE_ID"})

# PAYPAL-ASSUMPTION: PayPal wants BCP-47 style locales such as it-IT; a bare language is widened.
_LOCALES = {"it": "it-IT", "en": "en-US", "de": "de-DE", "fr": "fr-FR", "es": "es-ES"}

# (mode, client_id) -> (access_token, monotonic expiry). Process memory only.
_TOKENS: dict[tuple[str, str], tuple[str, float]] = {}
_TOKEN_LOCK = threading.Lock()


def clear_token_cache() -> None:
    with _TOKEN_LOCK:
        _TOKENS.clear()


def error_from_response(
    status: int, body: Any, *, header_debug_id: str | None = None
) -> PayPalError:
    """Map an HTTP error status plus PayPal's error body (name, details[].issue, debug_id)."""
    data = body if isinstance(body, dict) else {}
    details = data.get("details")
    first = (
        details[0] if isinstance(details, list) and details and isinstance(details[0], dict) else {}
    )
    issue = first.get("issue") or data.get("error")  # OAuth errors: {"error": "invalid_client"}
    issue = issue if isinstance(issue, str) else None
    name = data.get("name") if isinstance(data.get("name"), str) else None
    debug_id = data.get("debug_id") if isinstance(data.get("debug_id"), str) else header_debug_id
    message = f"PayPal {status} {name or ''} {issue or ''} debug_id={debug_id}".strip()
    kwargs: dict[str, Any] = {
        "debug_id": debug_id,
        "status_code": status,
        "issue": issue,
        "name": name,
    }
    if status >= 500:
        return ServerError(message, **kwargs)
    if status == 404 or issue in NOT_FOUND_ISSUES:
        return NotFound(message, **kwargs)
    if issue == "ORDER_NOT_APPROVED":
        return NotApproved(message, **kwargs)
    if issue == "ORDER_ALREADY_CAPTURED":
        return AlreadyCaptured(message, **kwargs)
    if issue in DECLINE_ISSUES:
        return Declined(message, **kwargs)
    return PayPalError(message, **kwargs)


class HttpPayPalClient:
    def __init__(self) -> None:
        self.mode = getattr(settings, "PAYPAL_MODE", "")
        self.client_id = getattr(settings, "PAYPAL_CLIENT_ID", "")
        self.client_secret = getattr(settings, "PAYPAL_CLIENT_SECRET", "")
        if self.mode not in BASE_URLS:
            raise NotConfigured(f"PAYPAL_MODE must be one of {sorted(BASE_URLS)}")
        if not self.client_id or not self.client_secret:
            raise NotConfigured("PayPal keys are not set")
        self.base_url = BASE_URLS[self.mode]

    @classmethod
    def is_configured(cls) -> bool:
        try:
            cls()
        except NotConfigured:
            return False
        return True

    # -- transport ---------------------------------------------------------------------------

    def _token(self) -> str:
        key = (self.mode, self.client_id)
        with _TOKEN_LOCK:
            cached = _TOKENS.get(key)
            if cached and cached[1] > time.monotonic():
                return cached[0]
        body = self._send(
            "POST",
            "/v1/oauth2/token",
            headers={"Accept": "application/json"},
            data={"grant_type": "client_credentials"},
            auth=(self.client_id, self.client_secret),
            timeout=(CONNECT_TIMEOUT, TOKEN_READ_TIMEOUT),
        )
        token = body.get("access_token")
        expires_in = body.get("expires_in")
        if not isinstance(token, str) or not isinstance(expires_in, int | float):
            raise InvalidResponse("bad OAuth token response")
        expiry = time.monotonic() + max(0.0, expires_in - TOKEN_SAFETY_SECONDS)
        with _TOKEN_LOCK:
            _TOKENS[key] = (token, expiry)
        return token

    def _send(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = self.base_url + path
        started = time.monotonic()
        try:
            resp = requests.request(method, url, allow_redirects=False, **kwargs)  # noqa: S113 (timeout is always in kwargs)
        except (requests.Timeout, requests.ConnectionError) as exc:
            logger.warning("paypal %s %s failed: %s", method, path, type(exc).__name__)
            raise Timeout(f"{type(exc).__name__} calling PayPal", issue="NO_ANSWER") from exc
        except requests.RequestException as exc:
            logger.warning("paypal %s %s failed: %s", method, path, type(exc).__name__)
            raise PayPalError(f"{type(exc).__name__} calling PayPal") from exc
        debug_id = resp.headers.get("Paypal-Debug-Id") or resp.headers.get("PayPal-Debug-Id")
        logger.info(
            "paypal %s %s -> %s debug_id=%s %.2fs",
            method,
            path,
            resp.status_code,
            debug_id,
            time.monotonic() - started,
        )
        try:
            body: Any = resp.json() if resp.content else {}
        except ValueError:
            body = None
        if resp.status_code >= 400 or not 200 <= resp.status_code < 300:
            if resp.status_code == 401:
                with _TOKEN_LOCK:
                    _TOKENS.pop((self.mode, self.client_id), None)
            raise error_from_response(resp.status_code, body, header_debug_id=debug_id)
        if not isinstance(body, dict):
            raise InvalidResponse(
                "PayPal answered with a body that is not a JSON object",
                debug_id=debug_id,
                status_code=resp.status_code,
            )
        return body

    def _call(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        request_id: str | None = None,
        read_timeout: float = READ_TIMEOUT,
        budget: float = TOTAL_BUDGET,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """`timeout` (seconds, whole call) lowers the budget for this one call: the caller has a
        deadline of its own (a web request on a sync worker)."""
        if timeout is not None:
            budget = min(budget, timeout)
        started = time.monotonic()
        token = self._token()
        elapsed = time.monotonic() - started
        read = read_timeout
        if timeout is not None or elapsed > 0.5:
            # a lower budget, or a token fetch that ate part of it: shrink the read timeout
            read = max(1.0, min(read_timeout, budget - CONNECT_TIMEOUT - elapsed))
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Prefer": "return=representation",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if request_id:
            headers["PayPal-Request-Id"] = request_id
        kwargs: dict[str, Any] = {"headers": headers, "timeout": (CONNECT_TIMEOUT, read)}
        if body is not None:
            kwargs["data"] = body
        return self._send(method, path, **kwargs)

    @staticmethod
    def _path_id(kind: str, value: str) -> str:
        if not valid_id(value):
            raise NotFound(f"invalid {kind} id", issue="INVALID_ID")
        return value

    # -- orders ------------------------------------------------------------------------------

    def create_order(
        self,
        *,
        amount: Decimal,
        currency: str,
        custom_id: str,
        invoice_id: str,
        request_id: str,
        locale: str,
        description: str | None = None,
    ) -> PayPalOrder:
        unit: dict[str, Any] = {
            "amount": {"currency_code": currency, "value": format_amount(amount)},
            "custom_id": custom_id,
            "invoice_id": invoice_id,
        }
        if description:
            unit["description"] = description[:127]
        payload = {
            "intent": "CAPTURE",
            "purchase_units": [unit],
            "payment_source": {
                "paypal": {
                    "experience_context": {
                        "shipping_preference": "NO_SHIPPING",
                        "user_action": "PAY_NOW",
                        "locale": _LOCALES.get(locale.lower(), locale),
                    }
                }
            },
        }
        data = self._call(
            "POST",
            "/v2/checkout/orders",
            body=json.dumps(payload).encode(),
            request_id=request_id,
        )
        return parse_order(data)

    def get_order(self, paypal_order_id: str, *, timeout: float | None = None) -> PayPalOrder:
        oid = self._path_id("order", paypal_order_id)
        return parse_order(self._call("GET", f"/v2/checkout/orders/{oid}", timeout=timeout))

    def capture_order(self, paypal_order_id: str, *, request_id: str) -> PayPalOrder:
        oid = self._path_id("order", paypal_order_id)
        # PAYPAL-ASSUMPTION: capture takes no body; PayPal accepts it with a JSON content type.
        data = self._call(
            "POST", f"/v2/checkout/orders/{oid}/capture", body=b"", request_id=request_id
        )
        return parse_order(data)

    # -- captures and refunds ----------------------------------------------------------------

    def get_capture(self, capture_id: str, *, timeout: float | None = None) -> PayPalCapture:
        cid = self._path_id("capture", capture_id)
        return parse_capture(self._call("GET", f"/v2/payments/captures/{cid}", timeout=timeout))

    def refund_capture(
        self,
        capture_id: str,
        *,
        amount: Decimal,
        currency: str,
        custom_id: str,
        note_to_payer: str,
        request_id: str,
    ) -> PayPalRefund:
        cid = self._path_id("capture", capture_id)
        payload = {
            "amount": {"currency_code": currency, "value": format_amount(amount)},
            "custom_id": custom_id,
            "note_to_payer": note_to_payer[:255],  # PAYPAL-ASSUMPTION: limit is 255 characters
        }
        data = self._call(
            "POST",
            f"/v2/payments/captures/{cid}/refund",
            body=json.dumps(payload).encode(),
            request_id=request_id,
        )
        return parse_refund(data)

    def get_refund(self, refund_id: str) -> PayPalRefund:
        rid = self._path_id("refund", refund_id)
        return parse_refund(self._call("GET", f"/v2/payments/refunds/{rid}"))

    # -- webhooks ----------------------------------------------------------------------------

    def verify_webhook_signature(
        self, *, raw_body: bytes, headers: Mapping[str, str], webhook_id: str
    ) -> bool:
        lowered = {k.lower(): v for k, v in headers.items()}
        fields = {
            "auth_algo": lowered.get("paypal-auth-algo"),
            "cert_url": lowered.get("paypal-cert-url"),
            "transmission_id": lowered.get("paypal-transmission-id"),
            "transmission_sig": lowered.get("paypal-transmission-sig"),
            "transmission_time": lowered.get("paypal-transmission-time"),
            "webhook_id": webhook_id,
        }
        if not all(isinstance(v, str) and v for v in fields.values()) or not raw_body:
            return False
        # The event is spliced in as bytes, never parsed and re-serialised (R1, T18).
        head = json.dumps(fields).encode()[:-1]  # drop the closing brace
        body = head + b', "webhook_event": ' + raw_body + b"}"
        data = self._call(
            "POST",
            "/v1/notifications/verify-webhook-signature",
            body=body,
            read_timeout=VERIFY_READ_TIMEOUT,
            budget=VERIFY_BUDGET,
        )
        return data.get("verification_status") == "SUCCESS"

    def get_webhook(self, webhook_id: str) -> PayPalWebhook:
        wid = self._path_id("webhook", webhook_id)
        return parse_webhook(self._call("GET", f"/v1/notifications/webhooks/{wid}"))
