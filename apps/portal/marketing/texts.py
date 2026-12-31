"""Words for the Coupons screens: status and type labels, and the translation of the plain-English
messages the marketing services raise (a `Msg` gets its values after the lookup)."""

from decimal import Decimal

from django.utils.functional import Promise
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from apps.marketing.presenter import describe
from apps.portal.stock.texts import translate

__all__ = [
    "APPLIES_LABELS",
    "KIND_LABELS",
    "STATUS_CLASS",
    "STATUS_LABELS",
    "kind_text",
    "short_span",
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


def short_span(seconds: float) -> str:
    """A time span short enough for one line of a list chip: "12m", "5h 20m", "2d 13h",
    "3 weeks", "4 months". Rounded down; never less than one minute."""
    minutes = max(int(seconds // 60), 1)
    hours, mins = divmod(minutes, 60)
    days, hrs = divmod(hours, 24)
    if hours < 1:
        return _("%(m)dm") % {"m": mins}
    if days < 1:
        return _("%(h)dh %(m)dm") % {"h": hours, "m": mins} if mins else _("%(h)dh") % {"h": hours}
    if days < 14:
        return _("%(d)dd %(h)dh") % {"d": days, "h": hrs} if hrs else _("%(d)dd") % {"d": days}
    if days < 60:
        weeks = days // 7
        return ngettext("%(n)d week", "%(n)d weeks", weeks) % {"n": weeks}
    months = days // 30
    return ngettext("%(n)d month", "%(n)d months", months) % {"n": months}
