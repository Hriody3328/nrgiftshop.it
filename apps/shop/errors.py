"""Typed errors of the shop-settings domain.

Portal views map them: PermissionDeniedError -> 403, ValidationFailed / ImageRejectedError ->
422, StaleEditError -> 409.
"""


class ShopError(Exception):
    """Base class. `reasons` are short English sentences the portal may show."""

    def __init__(self, message: str = "", *, reasons: list[str] | None = None) -> None:
        super().__init__(message)
        self.reasons: list[str] = reasons if reasons is not None else ([message] if message else [])


class PermissionDeniedError(ShopError):
    """The actor may not do this (no actor, staff, customer, inactive owner). -> 403"""


class ValidationFailed(ShopError):
    """Bad input. `errors` maps a field name to messages. -> 422"""

    def __init__(self, message: str = "", *, errors: dict[str, list[str]] | None = None) -> None:
        super().__init__(message)
        self.errors: dict[str, list[str]] = errors or {}


class ImageRejectedError(ValidationFailed):
    """Logo refused (type, size, pixels, unreadable). -> 422"""


class StaleEditError(ShopError):
    """The page was saved by someone else after this form was loaded. -> 409"""
