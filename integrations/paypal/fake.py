"""Scriptable fake PayPal client for tests (never allowed outside the test settings, S13/S14).

State is class-level, so a test and the code under test share one registry whatever instance they
hold. Call `FakePayPalClient.reset()` before each test.

Scripting (each method has its own FIFO queue):

    FakePayPalClient.script("get_capture", completed_capture(id="CAP1"))   # raw JSON dict or typed
    FakePayPalClient.script("capture_order", Declined(issue="INSTRUMENT_DECLINED"))  # raised
    FakePayPalClient.script("get_order", lambda **kw: order_json(id=kw["paypal_order_id"]))
    FakePayPalClient.script_always("verify_webhook_signature", True)

A scripted item is a raw PayPal JSON dict (parsed by the same parsers as the HTTP client), an
already typed result, an exception instance (raised), or a callable receiving the call's keyword
arguments and returning one of those. `create_order` has a default when nothing is scripted.

Every call asserts that no DB transaction is open (S15, T40) and is logged in `calls`.
"""

import itertools
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, ClassVar

from django.db import connections

from .protocol import (
    PayPalCapture,
    PayPalOrder,
    PayPalRefund,
    PayPalWebhook,
    format_amount,
    parse_capture,
    parse_order,
    parse_refund,
    parse_webhook,
)

DEFAULT_MERCHANT_ID = "MERCHANT123"


class TransactionOpenError(AssertionError):
    """A PayPal call was made while a DB transaction was open (S15)."""


@dataclass(frozen=True)
class Call:
    method: str
    kwargs: dict[str, Any]


def assert_no_open_transaction() -> None:
    """Fail if any DB connection is inside a transaction the code under test opened.

    A plain pytest-django / Django `TestCase` wraps the whole test in atomic blocks flagged
    `_from_testcase`; those are ignored (same idea as apps/stock/services/locks.py). Any other
    atomic block, or a TransactionTestCase transaction opened by the code, is a failure.
    """
    for conn in connections.all(initialized_only=True):
        for block in conn.atomic_blocks:
            if not getattr(block, "_from_testcase", False):
                raise TransactionOpenError(
                    f"PayPal call inside an open DB transaction (connection {conn.alias})"
                )


_COUNTER = itertools.count(1)


class FakePayPalClient:
    calls: ClassVar[list[Call]] = []
    _queues: ClassVar[dict[str, deque[Any]]] = defaultdict(deque)
    _always: ClassVar[dict[str, Any]] = {}

    # -- test API ----------------------------------------------------------------------------

    @classmethod
    def reset(cls) -> None:
        cls.calls = []
        cls._queues = defaultdict(deque)
        cls._always = {}

    @classmethod
    def script(cls, method: str, *items: Any) -> None:
        """Queue answers for `method`; each call consumes one."""
        cls._queues[method].extend(items)

    @classmethod
    def script_always(cls, method: str, item: Any) -> None:
        """Answer every call of `method` (after its queue is empty)."""
        cls._always[method] = item

    @classmethod
    def calls_to(cls, method: str) -> list[Call]:
        return [c for c in cls.calls if c.method == method]

    # -- engine ------------------------------------------------------------------------------

    def _next(self, method: str, kwargs: dict[str, Any], parse: Callable[[Any], Any]) -> Any:
        assert_no_open_transaction()
        cls = type(self)
        cls.calls.append(Call(method, dict(kwargs)))
        queue = cls._queues[method]
        if queue:
            item = queue.popleft()
        elif method in cls._always:
            item = cls._always[method]
        elif method == "create_order":
            item = order_json(
                id=f"FAKEORDER{next(_COUNTER)}",
                status="CREATED",
                amount=format_amount(kwargs["amount"]),
                currency=kwargs["currency"],
                custom_id=kwargs["custom_id"],
                invoice_id=kwargs["invoice_id"],
            )
        else:
            raise AssertionError(f"FakePayPalClient.{method} called with nothing scripted")
        if callable(item) and not isinstance(item, type):
            item = item(**kwargs)
        if isinstance(item, BaseException):
            raise item
        return parse(item) if isinstance(item, dict) else item

    # -- Protocol ----------------------------------------------------------------------------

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
        kw = {
            "amount": amount,
            "currency": currency,
            "custom_id": custom_id,
            "invoice_id": invoice_id,
            "request_id": request_id,
            "locale": locale,
            "description": description,
        }
        return self._next("create_order", kw, parse_order)

    def get_order(self, paypal_order_id: str, *, timeout: float | None = None) -> PayPalOrder:
        kw: dict[str, Any] = {"paypal_order_id": paypal_order_id}
        if timeout is not None:  # recorded only when given, so plain calls keep their old shape
            kw["timeout"] = timeout
        return self._next("get_order", kw, parse_order)

    def capture_order(self, paypal_order_id: str, *, request_id: str) -> PayPalOrder:
        kw = {"paypal_order_id": paypal_order_id, "request_id": request_id}
        return self._next("capture_order", kw, parse_order)

    def get_capture(self, capture_id: str, *, timeout: float | None = None) -> PayPalCapture:
        kw: dict[str, Any] = {"capture_id": capture_id}
        if timeout is not None:
            kw["timeout"] = timeout
        return self._next("get_capture", kw, parse_capture)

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
        kw = {
            "capture_id": capture_id,
            "amount": amount,
            "currency": currency,
            "custom_id": custom_id,
            "note_to_payer": note_to_payer,
            "request_id": request_id,
        }
        return self._next("refund_capture", kw, parse_refund)

    def get_refund(self, refund_id: str) -> PayPalRefund:
        return self._next("get_refund", {"refund_id": refund_id}, parse_refund)

    def verify_webhook_signature(
        self, *, raw_body: bytes, headers: Mapping[str, str], webhook_id: str
    ) -> bool:
        kw = {"raw_body": raw_body, "headers": dict(headers), "webhook_id": webhook_id}
        return bool(self._next("verify_webhook_signature", kw, lambda x: x))

    def get_webhook(self, webhook_id: str) -> PayPalWebhook:
        return self._next("get_webhook", {"webhook_id": webhook_id}, parse_webhook)

    @classmethod
    def is_configured(cls) -> bool:
        return True


# ---------------------------------------------------------------------------------------------
# Builders: sandbox-shaped raw JSON (payer data included on purpose, so redaction is exercised)
# ---------------------------------------------------------------------------------------------

_PAYER = {
    "name": {"given_name": "Mario", "surname": "Rossi"},
    "email_address": "mario.rossi@example.com",
    "payer_id": "PAYERID123",
    "address": {"country_code": "IT"},
}


def _money(value: str, currency: str) -> dict[str, str]:
    return {"currency_code": currency, "value": value}


def _api(path: str) -> str:
    return f"https://api.sandbox.paypal.com{path}"


def capture_json(
    *,
    id: str = "CAP0001",
    status: str = "COMPLETED",
    amount: str = "10.00",
    currency: str = "EUR",
    merchant_id: str = DEFAULT_MERCHANT_ID,
    custom_id: str | None = "attempt-1",
    invoice_id: str | None = "NRG-1",
    order_id: str | None = "ORD0001",
    fee: str | None = "0.60",
    net: str | None = "9.40",
    status_details: dict[str, str] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": id,
        "status": status,
        "amount": _money(amount, currency),
        "payee": {"email_address": "shop@example.com", "merchant_id": merchant_id},
        "final_capture": True,
        "create_time": "2026-12-15T10:00:00Z",
        "update_time": "2026-12-15T10:00:01Z",
        "links": [
            {"href": _api(f"/v2/payments/captures/{id}"), "rel": "self", "method": "GET"},
            {"href": _api(f"/v2/payments/captures/{id}/refund"), "rel": "refund", "method": "POST"},
        ],
    }
    if custom_id is not None:
        data["custom_id"] = custom_id
    if invoice_id is not None:
        data["invoice_id"] = invoice_id
    if order_id is not None:
        data["supplementary_data"] = {"related_ids": {"order_id": order_id}}
        data["links"].append(
            {"href": _api(f"/v2/checkout/orders/{order_id}"), "rel": "up", "method": "GET"}
        )
    if fee is not None and net is not None:
        data["seller_receivable_breakdown"] = {
            "gross_amount": _money(amount, currency),
            "paypal_fee": _money(fee, currency),
            "net_amount": _money(net, currency),
        }
    if status_details:
        data["status_details"] = status_details
    return data


def completed_capture(**kw: Any) -> dict[str, Any]:
    return capture_json(status="COMPLETED", **kw)


def pending_capture(**kw: Any) -> dict[str, Any]:
    kw.setdefault("fee", None)
    return capture_json(status="PENDING", status_details={"reason": "PENDING_REVIEW"}, **kw)


def declined_capture(**kw: Any) -> dict[str, Any]:
    kw.setdefault("fee", None)
    return capture_json(status="DECLINED", **kw)


def order_json(
    *,
    id: str = "ORD0001",
    status: str = "CREATED",
    amount: str = "10.00",
    currency: str = "EUR",
    merchant_id: str = DEFAULT_MERCHANT_ID,
    custom_id: str | None = "attempt-1",
    invoice_id: str | None = "NRG-1",
    captures: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    unit: dict[str, Any] = {
        "reference_id": "default",
        "amount": _money(amount, currency),
        "payee": {"email_address": "shop@example.com", "merchant_id": merchant_id},
        "shipping": {
            "name": {"full_name": "Mario Rossi"},
            "address": {"address_line_1": "Via Roma 1"},
        },
    }
    if custom_id is not None:
        unit["custom_id"] = custom_id
    if invoice_id is not None:
        unit["invoice_id"] = invoice_id
    if captures:
        unit["payments"] = {"captures": captures}
    data: dict[str, Any] = {
        "id": id,
        "intent": "CAPTURE",
        "status": status,
        "purchase_units": [unit],
        "create_time": "2026-12-15T10:00:00Z",
        "links": [{"href": _api(f"/v2/checkout/orders/{id}"), "rel": "self", "method": "GET"}],
    }
    if status in {"APPROVED", "COMPLETED"}:
        data["payer"] = dict(_PAYER)
        data["payment_source"] = {
            "paypal": {
                "email_address": _PAYER["email_address"],
                "account_id": "PAYERID123",
                "account_status": "VERIFIED",
                "name": _PAYER["name"],
            }
        }
    return data


def completed_order(
    *,
    capture: dict[str, Any] | None = None,
    order_id: str = "ORD0001",
    capture_id: str = "CAP0001",
    amount: str = "10.00",
    currency: str = "EUR",
    merchant_id: str = DEFAULT_MERCHANT_ID,
    custom_id: str | None = "attempt-1",
    invoice_id: str | None = "NRG-1",
) -> dict[str, Any]:
    """Order as returned by the capture call. Real capture-call bodies lack supplementary_data."""
    cap = capture or capture_json(
        id=capture_id,
        amount=amount,
        currency=currency,
        merchant_id=merchant_id,
        custom_id=custom_id,
        invoice_id=invoice_id,
        order_id=None,
    )
    return order_json(
        id=order_id,
        status="COMPLETED",
        amount=amount,
        currency=currency,
        merchant_id=merchant_id,
        custom_id=custom_id,
        invoice_id=invoice_id,
        captures=[cap],
    )


def refund_json(
    *,
    id: str = "REF0001",
    capture_id: str = "CAP0001",
    status: str = "COMPLETED",
    amount: str = "5.00",
    currency: str = "EUR",
    custom_id: str | None = "refund-request-1",
    invoice_id: str | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": id,
        "status": status,
        "amount": _money(amount, currency),
        "create_time": "2026-12-15T11:00:00Z",
        "update_time": "2026-12-15T11:00:01Z",
        "links": [
            {"href": _api(f"/v2/payments/refunds/{id}"), "rel": "self", "method": "GET"},
            {"href": _api(f"/v2/payments/captures/{capture_id}"), "rel": "up", "method": "GET"},
        ],
    }
    if custom_id is not None:
        data["custom_id"] = custom_id
    if invoice_id is not None:
        data["invoice_id"] = invoice_id
    return data


def webhook_event_json(
    event_type: str,
    resource: dict[str, Any],
    *,
    event_id: str = "WH-EVENT-0001",
    resource_type: str = "capture",
) -> dict[str, Any]:
    return {
        "id": event_id,
        "event_version": "1.0",
        "create_time": "2026-12-15T10:00:02.000Z",
        "resource_type": resource_type,
        "resource_version": "2.0",
        "event_type": event_type,
        "summary": f"{event_type} (fake)",
        "resource": resource,
        "links": [
            {
                "href": _api(f"/v1/notifications/webhooks-events/{event_id}"),
                "rel": "self",
                "method": "GET",
            }
        ],
    }


def webhook_json(
    *,
    id: str = "WEBHOOK123",
    url: str = "https://example.com/payments/paypal/webhook/",
    event_types: tuple[str, ...] = (
        "PAYMENT.CAPTURE.COMPLETED",
        "PAYMENT.CAPTURE.PENDING",
        "PAYMENT.CAPTURE.DENIED",
        "PAYMENT.CAPTURE.REFUNDED",
        "PAYMENT.CAPTURE.REVERSED",
    ),
) -> dict[str, Any]:
    return {"id": id, "url": url, "event_types": [{"name": n} for n in event_types]}
