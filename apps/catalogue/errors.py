"""Typed errors of the catalogue domain.

Portal views map them: PermissionDeniedError -> 403, ValidationFailed / ImageRejectedError ->
422, every other CatalogueError -> 409 (stale edit, in use, limit, activation rule).
"""


class CatalogueError(Exception):
    """Base class. `reasons` are short English sentences the portal may show."""

    def __init__(self, message: str = "", *, reasons: list[str] | None = None) -> None:
        super().__init__(message)
        self.reasons: list[str] = reasons if reasons is not None else ([message] if message else [])


class PermissionDeniedError(CatalogueError):
    """The actor may not do this (staff on a price, no actor, wrong role). -> 403"""


class ValidationFailed(CatalogueError):
    """Bad input. `errors` maps a field name to messages. -> 422"""

    def __init__(self, message: str = "", *, errors: dict[str, list[str]] | None = None) -> None:
        super().__init__(message)
        self.errors: dict[str, list[str]] = errors or {}


class ImageRejectedError(ValidationFailed):
    """Upload refused (type, size, pixels, unreadable). -> 422"""


class StaleEditError(CatalogueError):
    """The record changed after the form was loaded. -> 409"""


class ActivationError(CatalogueError):
    """An activation rule (F11) blocks this change. `reasons` lists every failed rule. -> 409"""


class LimitError(CatalogueError):
    """A hard limit is reached (6 images, 2 options). -> 409"""


class InUseError(CatalogueError):
    """Something still uses the record ("deactivate instead"). -> 409"""


class ConflictError(CatalogueError):
    """The change collides with existing data (duplicate combination, SKU). -> 409"""


class TooManyIdsError(CatalogueError):
    """A bulk action got more ids than allowed. -> 400"""


class PriceTokenError(CatalogueError):
    """The bulk price token is invalid or expired (15 minutes). Start a new preview."""


class PriceChangedError(CatalogueError):
    """Prices changed since the preview; nothing was applied. Show a new preview."""
