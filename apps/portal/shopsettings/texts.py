"""Translate the plain-English messages of `apps.shop` for the pages.

Services and selectors speak English (D0008: no UI language in the domain). Static messages are
looked up as they are; messages with numbers are matched against a template and re-built from
the translated template."""

import re
from functools import cache

from django.utils.translation import gettext, gettext_noop

from apps.shop.models import MIN_DEPOSIT_WHEN_B

# Static msgids emitted by apps/shop (listed so makemessages / the .po script find them).
STATIC = (
    gettext_noop("An amount is required."),
    gettext_noop("Enter a WhatsApp number of 8 to 15 digits (a leading + is allowed)."),
    gettext_noop("Enter a full https:// link to instagram.com."),
    gettext_noop("Enter a full https:// link to facebook.com."),
    gettext_noop("Enter a valid amount."),
    gettext_noop("The amount must be more than zero."),
    gettext_noop("The amount cannot be negative."),
    gettext_noop("The amount is too large."),
    gettext_noop("This field is required."),
    gettext_noop("Use a single line."),
    gettext_noop("The CAP is 5 digits."),
    gettext_noop("The province is 2 letters (for example FI)."),
    gettext_noop("Enter a valid email address."),
    gettext_noop("The email address is too long."),
    gettext_noop("Pay in full (PayPal) stays on."),
    gettext_noop("Enter a whole number from 0 to 100."),
    gettext_noop(
        f"With deposit + cash on delivery on, the minimum deposit is at least "
        f"{MIN_DEPOSIT_WHEN_B} "
        "(PayPal cannot charge 0)."
    ),
    gettext_noop("The VAT number (P.IVA) must be 11 digits."),
    gettext_noop("The VAT number (P.IVA) is not valid (check digit)."),
    gettext_noop("Enter a phone number of 6 to 15 digits (a leading + is allowed)."),
    gettext_noop("Only Express has a cut-off time."),
    gettext_noop("Turn on at least one shipping method."),
    gettext_noop("Express is the only method on: add at least one CAP."),
    gettext_noop("These settings were changed after this form was opened."),
    gettext_noop("File is empty or too large."),
    gettext_noop("Only JPEG, PNG, GIF and WebP images are allowed."),
    gettext_noop("The file is not a readable image."),
    gettext_noop("The image has too many pixels."),
    gettext_noop("Choose keep or refund."),
    gettext_noop("Choose a carrier from the list."),
    gettext_noop("Express is on but has no CAPs: it is offered to nobody."),
    gettext_noop("The cash-on-delivery CAP list is empty: options B and C work only with Pickup."),
    gettext_noop(
        "Options B and C cannot be used: Pickup is off and no Express CAP is "
        "also a cash-on-delivery CAP (D1)."
    ),
    gettext_noop(
        "1 COD CAP is not in the Express list (payment options B and C are impossible there, D1)."
    ),
)

# Messages with values. `%(name)s` marks the variable parts.
TEMPLATES = (
    gettext_noop("At most %(n)s characters."),
    gettext_noop("At most %(n)s lines."),
    gettext_noop("Enter a whole number from %(low)s to %(high)s."),
    gettext_noop("Not a valid CAP (5 digits): %(bad)s"),
    gettext_noop("At most %(n)s CAPs are allowed."),
    gettext_noop("Unknown shipping method: %(code)s"),
    gettext_noop("Missing shipping method: %(code)s"),
    gettext_noop(
        "%(n)s COD CAPs are not in the Express list "
        "(payment options B and C are impossible there, D1)."
    ),
    gettext_noop("Example: %(total)s order -> deposit %(deposit)s - on delivery %(rest)s"),
    gettext_noop(
        "The deposit on a %(total)s order is under %(limit)s: risky for cash on delivery."
    ),
    gettext_noop("The pay-later limit is above %(limit)s."),
)

_VAR = re.compile(r"%\((\w+)\)s")


@cache
def _patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    out = []
    for template in TEMPLATES:
        parts = _VAR.split(template)  # text, name, text, name, ... text
        regex = "".join(f"(?P<{p}>.+?)" if i % 2 else re.escape(p) for i, p in enumerate(parts))
        out.append((template, re.compile(f"^{regex}$")))
    return tuple(out)


def translate(message: str) -> str:
    """Translated text of a shop message (unknown text is returned unchanged)."""
    translated = gettext(message)
    if translated != message:
        return translated
    for template, pattern in _patterns():
        match = pattern.match(message)
        if match:
            return gettext(template) % match.groupdict()
    return message
