"""PayPal adapter contract: Protocol, typed results, typed errors and the response parsers.

Only this package talks to PayPal. There is deliberately no generic "GET this URL" method (A15):
every read is by resource id, and ids are validated before they are put in a path.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

# ---------------------------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------------------------


class PayPalError(Exception):
    """Base error. Carries what PayPal told us so it can be logged and shown to the owner."""

    def __init__(
        self,
        message: str = "",
        *,
        debug_id: str | None = None,
        status_code: int | None = None,
        issue: str | None = None,
        name: str | None = None,
    ) -> None:
        super().__init__(message or issue or name or self.__class__.__name__)
        self.debug_id = debug_id
        self.status_code = status_code
        self.issue = issue
        self.name = name


class Timeout(PayPalError):
    """No answer in time (or the connection broke): the outcome at PayPal is UNKNOWN.

    Retry only with the same request id.
    """


class Declined(PayPalError):
    """A definite decline (e.g. INSTRUMENT_DECLINED). `issue` says which."""


class NotApproved(PayPalError):
    """ORDER_NOT_APPROVED: capture was posted before the buyer approved."""


class AlreadyCaptured(PayPalError):
    """ORDER_ALREADY_CAPTURED: GET the order and take the capture from there."""


class NotFound(PayPalError):
    """404 (or an id that cannot exist)."""


class ServerError(PayPalError):
    """5xx from PayPal: the outcome is unknown, like a timeout."""


class NotConfigured(PayPalError):
    """Keys or mode missing or invalid."""


class InvalidResponse(PayPalError):
    """PayPal answered 2xx but the body is not the shape we rely on."""


class InvalidAmount(InvalidResponse):
    """An amount is not a plain number with at most 2 decimals."""


# ---------------------------------------------------------------------------------------------
# Typed results
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PayPalCapture:
    id: str
    status: str  # COMPLETED, PENDING, DECLINED, REFUNDED, PARTIALLY_REFUNDED, FAILED, ...
    amount: Decimal
    currency: str
    payee_merchant_id: str | None
    custom_id: str | None
    invoice_id: str | None
    paypal_order_id: str | None  # supplementary_data.related_ids.order_id
    fee: Decimal | None
    net: Decimal | None
    create_time: str | None
    raw: dict[str, Any] = field(repr=False, compare=False, default_factory=dict)  # redacted


@dataclass(frozen=True)
class PayPalOrder:
    id: str
    status: str  # CREATED, APPROVED, COMPLETED, VOIDED, PAYER_ACTION_REQUIRED, ...
    amount: Decimal
    currency: str
    payee_merchant_id: str | None
    custom_id: str | None
    invoice_id: str | None
    captures: tuple[PayPalCapture, ...]
    raw: dict[str, Any] = field(repr=False, compare=False, default_factory=dict)  # redacted


@dataclass(frozen=True)
class PayPalRefund:
    id: str
    status: str  # COMPLETED, PENDING, FAILED, CANCELLED
    amount: Decimal
    currency: str
    custom_id: str | None
    invoice_id: str | None
    capture_id: str | None  # parsed from links[rel=up]; None if there is no strict match
    create_time: str | None
    raw: dict[str, Any] = field(repr=False, compare=False, default_factory=dict)  # redacted


@dataclass(frozen=True)
class PayPalWebhook:
    id: str
    url: str | None
    event_types: tuple[str, ...]
    raw: dict[str, Any] = field(repr=False, compare=False, default_factory=dict)  # redacted


# ---------------------------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------------------------


class PayPalClient(Protocol):
    """One method per PayPal call. Each makes ONE HTTP request (no internal retries)."""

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
    ) -> PayPalOrder: ...

    def get_order(self, paypal_order_id: str, *, timeout: float | None = None) -> PayPalOrder:
        """`timeout` = the most seconds this one call may take (connect + read)."""
        ...

    def capture_order(self, paypal_order_id: str, *, request_id: str) -> PayPalOrder:
        """Raise NotApproved / AlreadyCaptured / Declined / Timeout / ServerError."""
        ...

    def get_capture(self, capture_id: str, *, timeout: float | None = None) -> PayPalCapture:
        """`timeout` = the most seconds this one call may take (connect + read)."""
        ...

    def refund_capture(
        self,
        capture_id: str,
        *,
        amount: Decimal,
        currency: str,
        custom_id: str,
        note_to_payer: str,
        request_id: str,
    ) -> PayPalRefund: ...

    def get_refund(self, refund_id: str) -> PayPalRefund: ...

    def verify_webhook_signature(
        self, *, raw_body: bytes, headers: Mapping[str, str], webhook_id: str
    ) -> bool:
        """True only for verification_status SUCCESS. A PayPal error / timeout raises."""
        ...

    def get_webhook(self, webhook_id: str) -> PayPalWebhook: ...


# ---------------------------------------------------------------------------------------------
# Parsers (shared by the HTTP client and the fake, so both produce identical objects)
# ---------------------------------------------------------------------------------------------

_AMOUNT_RE = re.compile(r"\d{1,12}(?:\.\d{1,2})?")
_CURRENCY_RE = re.compile(r"[A-Z]{3}")
# At most 40: the ledger and attempt columns holding these ids are varchar(40), so a longer id is
# refused here, before any DB write.
_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
# PAYPAL-ASSUMPTION: a refund "up" link points at the capture on api(-m)[.sandbox].paypal.com.
_UP_CAPTURE_RE = re.compile(
    r"https://api(?:-m)?\.(?:sandbox\.)?paypal\.com/v2/payments/captures/([A-Za-z0-9_-]{1,40})"
)


def valid_id(value: object) -> bool:
    return isinstance(value, str) and _ID_RE.fullmatch(value) is not None


def parse_amount(value: object) -> Decimal:
    """PayPal money string -> Decimal. Refuses non-strings, signs, exponents, > 2 decimals."""
    if not isinstance(value, str) or _AMOUNT_RE.fullmatch(value) is None:
        raise InvalidAmount(f"not a plain amount: {value!r}")
    try:
        return Decimal(value)
    except InvalidOperation as exc:  # pragma: no cover - regex already guards this
        raise InvalidAmount(f"not a plain amount: {value!r}") from exc


def format_amount(value: Decimal) -> str:
    """Decimal -> '12.50' for a request body. Refuses floats, <= 0 and more than 2 decimals."""
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise InvalidAmount(f"amount must be a positive Decimal: {value!r}")
    if value != value.quantize(Decimal("0.01")):
        raise InvalidAmount(f"more than 2 decimals: {value!r}")
    return format(value.quantize(Decimal("0.01")), "f")


def _money(obj: object) -> tuple[Decimal, str]:
    if not isinstance(obj, dict):
        raise InvalidResponse("missing amount")
    currency = obj.get("currency_code")
    if not isinstance(currency, str) or _CURRENCY_RE.fullmatch(currency) is None:
        raise InvalidResponse(f"bad currency: {currency!r}")
    return parse_amount(obj.get("value")), currency


def _opt_money(obj: object) -> Decimal | None:
    return _money(obj)[0] if isinstance(obj, dict) else None


def _str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise InvalidResponse(f"missing {key}")
    return value


def _opt_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def parse_up_capture_id(links: object) -> str | None:
    """Capture id from links[rel=up], strict regex; None when there is no match."""
    if not isinstance(links, list):
        return None
    for link in links:
        if isinstance(link, dict) and link.get("rel") == "up":
            href = link.get("href")
            match = _UP_CAPTURE_RE.fullmatch(href) if isinstance(href, str) else None
            if match:
                return match.group(1)
    return None


def parse_capture(
    data: Mapping[str, Any], *, fallback_order_id: str | None = None
) -> PayPalCapture:
    from .redact import redact

    amount, currency = _money(data.get("amount"))
    payee = data.get("payee")
    related = (data.get("supplementary_data") or {}).get("related_ids") or {}
    breakdown = data.get("seller_receivable_breakdown") or {}
    order_id = related.get("order_id") if isinstance(related, dict) else None
    return PayPalCapture(
        id=_str(data, "id"),
        status=_str(data, "status"),
        amount=amount,
        currency=currency,
        payee_merchant_id=_opt_str(payee, "merchant_id") if isinstance(payee, dict) else None,
        custom_id=_opt_str(data, "custom_id"),
        invoice_id=_opt_str(data, "invoice_id"),
        paypal_order_id=order_id if isinstance(order_id, str) and order_id else fallback_order_id,
        fee=_opt_money(breakdown.get("paypal_fee")),
        net=_opt_money(breakdown.get("net_amount")),
        create_time=_opt_str(data, "create_time"),
        raw=redact(dict(data)),
    )


def parse_order(data: Mapping[str, Any]) -> PayPalOrder:
    from .redact import redact

    order_id = _str(data, "id")
    units = data.get("purchase_units")
    if not isinstance(units, list) or len(units) != 1 or not isinstance(units[0], dict):
        raise InvalidResponse("expected exactly one purchase unit")
    unit = units[0]
    amount, currency = _money(unit.get("amount"))
    payee = unit.get("payee")
    raw_caps = (unit.get("payments") or {}).get("captures") or []
    return PayPalOrder(
        id=order_id,
        status=_str(data, "status"),
        amount=amount,
        currency=currency,
        payee_merchant_id=_opt_str(payee, "merchant_id") if isinstance(payee, dict) else None,
        custom_id=_opt_str(unit, "custom_id"),
        invoice_id=_opt_str(unit, "invoice_id"),
        captures=tuple(parse_capture(c, fallback_order_id=order_id) for c in raw_caps),
        raw=redact(dict(data)),
    )


def parse_refund(data: Mapping[str, Any]) -> PayPalRefund:
    from .redact import redact

    amount, currency = _money(data.get("amount"))
    return PayPalRefund(
        id=_str(data, "id"),
        status=_str(data, "status"),
        amount=amount,
        currency=currency,
        # PAYPAL-ASSUMPTION (A7): GET /v2/payments/refunds/{id} echoes the custom_id we sent.
        custom_id=_opt_str(data, "custom_id"),
        invoice_id=_opt_str(data, "invoice_id"),
        capture_id=parse_up_capture_id(data.get("links")),
        create_time=_opt_str(data, "create_time"),
        raw=redact(dict(data)),
    )


def parse_webhook(data: Mapping[str, Any]) -> PayPalWebhook:
    from .redact import redact

    types = data.get("event_types") or []
    names = tuple(
        t["name"] for t in types if isinstance(t, dict) and isinstance(t.get("name"), str)
    )
    return PayPalWebhook(
        id=_str(data, "id"), url=_opt_str(data, "url"), event_types=names, raw=redact(dict(data))
    )
