"""Typed errors of the stock domain.

Portal views map them: PermissionDeniedError -> 403, ValidationFailed -> 422, every other
StockError -> 409 (stale edit, short stock, locked, duplicate entry key).
"""

from typing import Any


class Msg(str):
    """A message id plus the values to put in after it is translated (`texts.translate`).

    The text itself stays the plain English msgid, so `gettext` can match it; formatting with
    `params` happens only after the lookup.
    """

    params: dict[str, Any]

    def __new__(cls, msgid: str, **params: Any) -> "Msg":
        obj = super().__new__(cls, msgid)
        obj.params = params
        return obj


class StockError(Exception):
    """Base class. `reasons` are short English sentences the portal may show."""

    def __init__(self, message: str = "", *, reasons: list[str] | None = None) -> None:
        super().__init__(message)
        self.reasons: list[str] = reasons if reasons is not None else ([message] if message else [])


class PermissionDeniedError(StockError):
    """The actor may not do this (no actor, customer, inactive, staff on an owner action). -> 403"""


class ValidationFailed(StockError):
    """Bad input. `errors` maps a field name to messages. -> 422"""

    def __init__(self, message: str = "", *, errors: dict[str, list[str]] | None = None) -> None:
        super().__init__(message)
        self.errors: dict[str, list[str]] = errors or {}


class StaleEditError(StockError):
    """The record changed after the form was loaded. -> 409"""


class ShortStockError(StockError):
    """Not enough free units (`available` = what could have been taken). -> 409"""

    def __init__(self, message: str = "", *, variant_id: int, available: int) -> None:
        super().__init__(message)
        self.variant_id = variant_id
        self.available = available


class ReservationMissing(StockError):
    """A line to consume or deliver has no active reservation (released, consumed or never made).
    Nothing was written. -> 409"""

    def __init__(self, message: str = "", *, order_line_ids: list[int]) -> None:
        super().__init__(message)
        self.order_line_ids = order_line_ids


class LockedError(StockError):
    """The change is no longer allowed (window closed, lot used, purchase voided). -> 409"""


class DuplicateEntryError(StockError):
    """The `entry_key` belongs to another user's purchase. -> 409"""


class AlreadySavedError(StockError):
    """The one-time `batch` of this request already wrote its movements (a replayed POST).
    Nothing was written this time. The portal shows "Already saved". -> 409"""


class LockOrderError(RuntimeError):
    """Programming error: stock rows were locked out of the global order (see `lock_stock`)."""


class NothingChangedError(StockError):
    """An edit that changes nothing (nothing written). The portal shows "Nothing changed". -> 409"""
