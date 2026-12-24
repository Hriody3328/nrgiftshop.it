"""Typed errors of the marketing services. The portal maps `status`: 403 permission, 404 missing,
409 stale / locked / state, 422 validation. `code` is a stable machine key; messages are `Msg`
ids (plain English msgids, values put in after the lookup)."""

from typing import Any

from django.utils.translation import gettext_noop

from apps.stock.errors import Msg

__all__ = [
    "CouponNotFound",
    "CouponStateError",
    "LockedField",
    "MarketingError",
    "Msg",
    "OfferLockedField",
    "OfferNotFound",
    "OfferStateError",
    "PermissionDeniedError",
    "StaleCoupon",
    "StaleOffer",
    "ValidationFailed",
]


class MarketingError(Exception):
    status = 400
    code = "error"

    def __init__(self, message: str = "", **extra: Any) -> None:
        super().__init__(message)
        self.reasons: list[str] = [message] if message else []
        self.extra = extra


class PermissionDeniedError(MarketingError):
    status = 403
    code = "forbidden"


class CouponNotFound(MarketingError):
    status = 404
    code = "not_found"


class StaleCoupon(MarketingError):
    """The form was loaded before the coupon last changed. Nothing was written. 409"""

    status = 409
    code = "stale"

    def __init__(self, message: str = "", **extra: Any) -> None:
        super().__init__(
            message or Msg(gettext_noop("This coupon changed since you opened it. Reload it.")),
            **extra,
        )


class LockedField(MarketingError):
    """A field that is locked after the first use was changed (K26). `fields` names them. 409"""

    status = 409
    code = "locked_field"

    def __init__(self, fields: tuple[str, ...]) -> None:
        super().__init__(
            Msg(gettext_noop("These fields are locked after the first use: duplicate instead.")),
            fields=fields,
        )
        self.fields = fields


class OfferLockedField(LockedField):
    """The start or the slug of an offer that has started was changed (OF22). 409"""

    def __init__(self, fields: tuple[str, ...]) -> None:
        MarketingError.__init__(
            self,
            Msg(
                gettext_noop("The offer has started: its start time and slug can no longer change.")
            ),
            fields=fields,
        )
        self.fields = fields


class CouponStateError(MarketingError):
    """The action does not fit the coupon's state (e.g. End now before the start). 409"""

    status = 409
    code = "state"


class ValidationFailed(MarketingError):
    """Bad input; `errors` maps a field name to messages. 422"""

    status = 422
    code = "validation"

    def __init__(self, message: str = "", *, errors: dict[str, list[str]] | None = None) -> None:
        super().__init__(message)
        self.errors: dict[str, list[str]] = errors or {}


class OfferNotFound(MarketingError):
    status = 404
    code = "not_found"


class StaleOffer(MarketingError):
    """The form was loaded before the offer last changed. Nothing was written. 409"""

    status = 409
    code = "stale"

    def __init__(self, message: str = "", **extra: Any) -> None:
        super().__init__(
            message or Msg(gettext_noop("This offer changed since you opened it. Reload it.")),
            **extra,
        )


class OfferStateError(MarketingError):
    """The action does not fit the offer's state (End now before the start, delete after the
    start or with orders, edit of an ended offer). 409"""

    status = 409
    code = "state"
