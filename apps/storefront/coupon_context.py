"""Coupon plumbing shared by the cart and checkout views (plan-011 C3).

The code lives in the session (`apps.marketing.session`); a view prices with it and shows the
result through `line_for`. K24: a hard error (invalid, expired, used up, already used) removes the
code from the session as soon as it has been shown, so the next page is clean.
"""

from decimal import Decimal
from typing import Any

from django.http import HttpRequest
from django.utils.translation import get_language

from apps.marketing import messages, rules, session
from apps.marketing.identity import customer_for_user
from apps.marketing.presenter import CouponLine, coupon_line
from apps.orders.pricing import Quote


def lang() -> str:
    code = (get_language() or "it")[:2]
    return code if code in ("it", "en") else "it"


def pricing_kwargs(request: HttpRequest) -> dict[str, Any]:
    """`cart_view` keyword arguments: the session code and who is asking (None for a guest)."""
    return {
        "coupon_code": session.get_code(request),
        "customer": customer_for_user(getattr(request, "user", None)),
    }


def line_for(request: HttpRequest, quote: Quote) -> CouponLine | None:
    """The coupon line of `quote` in the page language; a hard error clears the session code."""
    line = coupon_line(quote, lang=lang(), typed_code=session.get_code(request))
    if line is not None and line.hard:
        session.clear_code(request)
    return line


def invalid_line(typed: str) -> CouponLine:
    """The line for text that fails the K1 format: refused without a lookup, nothing stored."""
    return CouponLine(
        code=typed,
        applied=False,
        amount_text="",
        free_shipping=False,
        discount=Decimal("0.00"),
        label="",
        error_key=rules.INVALID,
        message=messages.message_for(rules.INVALID),
        hard=True,
        notes=(),
    )
