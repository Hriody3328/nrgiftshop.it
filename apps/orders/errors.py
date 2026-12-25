"""Typed errors of the orders domain.

Views map them: PermissionDeniedError -> 403, ValidationFailed / OptionNotAllowed -> 400,
LimitReached -> 429, every other OrderError -> 409. Messages are `Msg` ids (plain English
msgids that `gettext` can match; the values go in after the lookup, like in `apps.stock`).
"""

from typing import Any

from django.utils.translation import gettext_noop

from apps.stock.errors import Msg

__all__ = [
    "CheckoutKeyUsed",
    "CouponRefused",
    "DuplicateEntry",
    "LimitReached",
    "Msg",
    "OfferChanged",
    "OptionNotAllowed",
    "OrderError",
    "Overpaid",
    "PaymentInFlight",
    "PaymentRefused",
    "PermissionDeniedError",
    "PinBlocked",
    "PinWrong",
    "PriceChanged",
    "QuoteRefused",
    "ReturnNotFound",
    "StaleOrder",
    "TransitionRefused",
    "ValidationFailed",
]


class OrderError(Exception):
    """Base class. `reasons` are short messages the portal / storefront may show."""

    def __init__(self, message: str = "", **extra: Any) -> None:
        super().__init__(message)
        self.reasons: list[str] = [message] if message else []
        self.extra = extra


class PermissionDeniedError(OrderError):
    """The actor may not do this (customer, inactive, staff on an owner action, own order). 403"""


class ValidationFailed(OrderError):
    """Bad input. `errors` maps a field name to messages. 422"""

    def __init__(self, message: str = "", *, errors: dict[str, list[str]] | None = None) -> None:
        super().__init__(message)
        self.errors: dict[str, list[str]] = errors or {}


class TransitionRefused(OrderError):
    """The status change (or the action) is not in the table, or a guard failed. 409"""


class StaleOrder(TransitionRefused):
    """The page was rendered from older data (balance, paid, row left) or its one-time form key
    was already used. Nothing was written. 409. Pass a custom message for "already done"."""

    def __init__(self, message: str = "", **extra: Any) -> None:
        super().__init__(
            message or Msg(gettext_noop("The order changed since you opened it.")), **extra
        )


class PriceChanged(OrderError):
    """The re-quote differs from the signed fingerprint of the page. Nothing was created. 409"""


class OfferChanged(PriceChanged):
    """An offer in the basket ended or changed since the page was rendered (or ran out under the
    lock). Nothing was created. 409. `reason` is "ended" or "changed"."""

    def __init__(self, message: str = "", *, reason: str = "changed") -> None:
        super().__init__(message)
        self.reason = reason


class CouponRefused(OrderError):
    """The coupon cannot be used (any more) for this order: nothing was created. 409.
    `code` is the coupon error key (`Quote.coupon_error`, e.g. "expired", "used_up")."""

    def __init__(self, message: str = "", *, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class QuoteRefused(OrderError):
    """The basket cannot be sold as asked (unbuyable line, caps, shipping). `codes` lists why."""

    def __init__(self, message: str = "", *, codes: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.codes = codes


class OptionNotAllowed(OrderError):
    """A forged or unavailable payment option (`reason` is the rules code). 400"""

    def __init__(self, message: str = "", *, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason


class LimitReached(OrderError):
    """Too many open unpaid orders, or too many expired ones lately. The message stays generic
    so nobody can probe who else is using the shop. 429"""


class CheckoutKeyUsed(OrderError):
    """The one-time `checkout_key` belongs to another session or account. 409"""


class PaymentInFlight(OrderError):
    """A PayPal attempt is approved or pending: the action must wait. 409"""


class PaymentRefused(OrderError):
    """A ledger rule refused the row (amount, status, reference, method). 409"""


class Overpaid(OrderError):
    """Closing would need a negative credit (more money in than due): flagged for the owner. 409"""


class PinWrong(OrderError):
    """The pickup PIN is missing or wrong (the failure was counted). 409"""


class PinBlocked(OrderError):
    """Too many wrong PINs: delivery is blocked until the owner resets it. 409"""


class DuplicateEntry(OrderError):
    """An `entry_key` that belongs to another user or order (returns, plan-012). 409"""

    def __init__(self, message: str = "", **extra: Any) -> None:
        super().__init__(message or Msg(gettext_noop("This entry was already used.")), **extra)


class ReturnNotFound(OrderError):
    """No such return, or not the customer's order (the same answer for both). 404"""

    def __init__(self, message: str = "", **extra: Any) -> None:
        super().__init__(message or Msg(gettext_noop("No such return.")), **extra)
