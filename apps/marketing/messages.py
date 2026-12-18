"""Customer-facing coupon texts (plan-011 K22, K24). Keys are the `Quote.coupon_error` values and
the notes of `rules`; texts are lazy msgids, translated where they are shown.

One generic "not valid" text covers unknown, paused, not started and personal-mismatch codes
(no enumeration, Q3).
"""

from decimal import Decimal

from django.utils.functional import Promise
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.core.money import format_eur

from . import rules

TEXTS: dict[str, Promise] = {
    rules.INVALID: _("This code is not valid."),
    rules.EXPIRED: _("This code has expired."),
    rules.USED_UP: _("This code has been used up."),
    rules.ALREADY_USED: _("You have already used this code."),
    rules.MINIMUM: _("Add a little more to your order to use this code."),
    rules.OFFER_ONLY: _("This code does not apply to items already on offer."),
    rules.NOT_APPLICABLE: _("This code does not apply to the items in your cart."),
    rules.NOTHING_TO_WAIVE: _("There is no shipping charge to waive on this order."),
    rules.NOTE_PENDING: _("Checked at checkout."),
    rules.NOTE_SHIPPING_NO_LONGER_FREE: _("With this code shipping is no longer free."),
}

HARD = frozenset({rules.INVALID, rules.EXPIRED, rules.USED_UP, rules.ALREADY_USED})  # K24


def is_hard(key: str | None) -> bool:
    """Hard errors remove the code from the session; soft ones keep it (K24). An unknown key is
    treated as hard (the generic "not valid")."""
    return key is not None and (key in HARD or key not in TEXTS)


def message_for(key: str) -> str:
    """The text of an error or note key in the active language (unknown key: generic)."""
    return str(TEXTS.get(key, TEXTS[rules.INVALID]))


def minimum_text(missing: Decimal) -> str:
    """The minimum-order message with the missing amount, e.g. "Add €8.00 more to use this code."
    (amounts always through `format_eur`, D16)."""
    return gettext("Add %(missing)s more to use this code.") % {"missing": format_eur(missing)}


def missing_from_notes(notes: tuple[str, ...]) -> Decimal | None:
    """The amount carried by the `missing:<amount>` note that comes with `minimum`."""
    for note in notes:
        if note.startswith(rules.NOTE_MISSING_PREFIX):
            try:
                return Decimal(note[len(rules.NOTE_MISSING_PREFIX) :])
            except ArithmeticError:
                return None
    return None
