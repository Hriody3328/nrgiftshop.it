"""Words for the Coupons screens: status and type labels, and the translation of the plain-English
messages the marketing services raise (a `Msg` gets its values after the lookup)."""

from decimal import Decimal

from django.utils.functional import Promise
from django.utils.translation import gettext_lazy

from apps.marketing.presenter import describe
from apps.portal.stock.texts import translate

__all__ = [
    "APPLIES_LABELS",
    "KIND_LABELS",
    "STATUS_CLASS",
    "STATUS_LABELS",
    "kind_text",
    "translate",
]

STATUS_LABELS: dict[str, Promise] = {
    "active": gettext_lazy("Active"),
    "scheduled": gettext_lazy("Scheduled"),
    "paused": gettext_lazy("Paused"),
    "expired": gettext_lazy("Expired"),
    "used_up": gettext_lazy("Used up"),
}
STATUS_CLASS = {
    "active": "",
    "scheduled": "warn",
    "paused": "off",
    "expired": "off",
    "used_up": "off",
}
KIND_LABELS: dict[str, Promise] = {
    "percent": gettext_lazy("Percentage"),
    "amount": gettext_lazy("Fixed amount"),
    "free_shipping": gettext_lazy("Free shipping"),
}
APPLIES_LABELS: dict[str, Promise] = {
    "all": gettext_lazy("Whole cart"),
    "categories": gettext_lazy("Some categories"),
    "products": gettext_lazy("Some products"),
}


def kind_text(kind: str, value: Decimal, max_discount: Decimal | None) -> str:
    """ "10% off (up to €20.00)", "€5.00 off" or "Free shipping" in the active language."""
    return describe(kind, value, max_discount)
