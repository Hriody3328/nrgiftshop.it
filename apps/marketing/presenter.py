"""The coupon line shown in cart, checkout and the portal preview (plan-011 R11, K29).

`coupon_line(quote, lang=..., typed_code=...)` turns a `Quote` into a `CouponLine` for the shared
partial `templates/marketing/_coupon_line.html`. It runs one small query (the coupon's customer
text and kind) and only when a coupon applied. `build_line` is the pure part; the portal preview
calls it with the text it just typed.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.utils import translation
from django.utils.translation import gettext

from apps.core.money import format_eur
from apps.orders.pricing import Quote

from . import messages, rules
from .models import Coupon, CouponKind


@dataclass(frozen=True)
class CouponLine:
    """What the partial prints (every string is already in the requested language)."""

    code: str  # the applied code, else the typed one ("" when nothing was typed)
    applied: bool
    amount_text: str  # "-€6.00" or "Free shipping"; "" when not applied
    free_shipping: bool
    discount: Decimal
    label: str  # the owner's customer text in the language (or a generic description)
    error_key: str  # "" when applied
    message: str  # error text ("" when applied)
    hard: bool  # True: show with role="alert"; the caller clears the session code (K24)
    notes: tuple[str, ...]  # translated remarks (pending, shipping no longer free)


def describe(kind: str, value: Decimal, max_discount: Decimal | None) -> str:
    """A generic description in the active language, used when the owner wrote no text."""
    if kind == CouponKind.PERCENT:
        text = gettext("%(value)s%% off") % {"value": f"{value.normalize():f}"}
        if max_discount is not None:
            text += " " + gettext("(up to %(max)s)") % {"max": format_eur(max_discount)}
        return text
    if kind == CouponKind.AMOUNT:
        return gettext("%(value)s off") % {"value": format_eur(value)}
    return gettext("Free shipping")


def build_line(
    quote: Quote,
    *,
    lang: str,
    typed_code: str = "",
    text_it: str = "",
    text_en: str = "",
    kind: str = "",
    value: Decimal = Decimal("0"),
    max_discount: Decimal | None = None,
) -> CouponLine | None:
    """Pure. None when no code was typed (`quote.coupon_code` empty and no error)."""
    if not quote.coupon_code and not quote.coupon_error:
        return None
    with translation.override(lang):
        notes = tuple(
            messages.message_for(n)
            for n in quote.notes
            if not n.startswith(rules.NOTE_MISSING_PREFIX)
            and n in (rules.NOTE_PENDING, rules.NOTE_SHIPPING_NO_LONGER_FREE)
        )
        if quote.coupon_code:
            free = quote.coupon_shipping_waived > 0
            own = (text_it if lang == "it" else text_en).strip()
            return CouponLine(
                code=quote.coupon_code,
                applied=True,
                amount_text=(
                    gettext("Free shipping") if free else format_eur(-quote.coupon_discount)
                ),
                free_shipping=free,
                discount=quote.coupon_discount,
                label=own or describe(kind, value, max_discount),
                error_key="",
                message="",
                hard=False,
                notes=notes,
            )
        key = quote.coupon_error or rules.INVALID
        missing = messages.missing_from_notes(quote.notes)
        text = (
            messages.minimum_text(missing)
            if key == rules.MINIMUM and missing is not None
            else messages.message_for(key)
        )
        return CouponLine(
            code=typed_code,
            applied=False,
            amount_text="",
            free_shipping=False,
            discount=Decimal("0.00"),
            label="",
            error_key=key,
            message=text,
            hard=messages.is_hard(key),
            notes=notes,
        )


def coupon_line(quote: Quote, *, lang: str, typed_code: str = "") -> CouponLine | None:
    """For the storefront: looks up the applied coupon's text and kind (one query)."""
    if not quote.coupon_code and not quote.coupon_error:
        return None
    row: dict[str, Any] | None = None
    if quote.coupon_code:
        found = (
            Coupon.objects.filter(code=quote.coupon_code)
            .values("text_it", "text_en", "kind", "value", "max_discount")
            .first()
        )
        row = dict(found) if found else None
    return build_line(quote, lang=lang, typed_code=typed_code, **(row or {}))
