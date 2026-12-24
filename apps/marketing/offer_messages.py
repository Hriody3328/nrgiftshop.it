"""Customer-facing offer texts (plan-010 F4, F6, OF9, OF14). Lazy msgids, translated where they are
shown; the keys are the `QuoteLine.offer_split` values and the `OfferChanged.reason` values.
"""

from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from . import offer_rules

# `OfferChanged.reason` -> the notice shown above the re-rendered checkout (OF14)
CHANGED_TEXTS: dict[str, Promise] = {
    "ended": _("The offer has ended, price updated."),
    "changed": _("The offer has changed, prices updated."),
}


def changed_text(reason: str) -> str:
    return str(CHANGED_TEXTS.get(reason, CHANGED_TEXTS["changed"]))


def split_note(split: str, offer_qty: int) -> str:
    """The note under a split cart line: "left" = all the offer units that are left, "max" = the
    per-order maximum. Empty for an unsplit line."""
    if split == offer_rules.SPLIT_LEFT:
        return ngettext(
            "Offer price applies to %(n)d unit (all that are left).",
            "Offer price applies to %(n)d units (all that are left).",
            offer_qty,
        ) % {"n": offer_qty}
    if split == offer_rules.SPLIT_MAX:
        return ngettext(
            "Offer price applies to the first %(n)d unit per order.",
            "Offer price applies to the first %(n)d units per order.",
            offer_qty,
        ) % {"n": offer_qty}
    return ""
