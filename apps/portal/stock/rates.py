"""Rate analysis for the portal (F10, F11): the stock card panel and the owner-only jump markers.

Everything here returns costs, so only the owner's views may call it (S2). The numbers come from
`apps.stock.selectors.rates`; this module only shapes them for templates.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.stock.selectors import rates as rate_selectors

RATE_UP_DAYS = 30  # "Rate up" = a jump on a lot received in the last 30 days


def _price_text(price: Decimal | None) -> str:
    return "" if price is None else f"{price:.2f}"


def panel(
    variant_id: int,
    *,
    price_value: str | None = None,
    errors: list[str] | None = None,
    field_errors: list[str] | None = None,
    stale: bool = False,
) -> dict[str, Any]:
    """Context of `stock/_rates.html`. `price_value` is what the owner typed (kept on an error)."""
    change = rate_selectors.rate_change(variant_id)
    suggested = change.suggested_price if change else None
    default = suggested if suggested is not None else (change.price if change else None)
    return {
        "change": change,
        "suggested": suggested,
        "price_value": price_value if price_value is not None else _price_text(default),
        "expected_price": _price_text(change.price) if change else "",
        "error_lines": errors or [],
        "field_errors": field_errors or [],
        "stale": stale,
    }


def recent_jumps() -> dict[int, rate_selectors.RateJump]:
    """The newest jump per variant over the last RATE_UP_DAYS days (one query)."""
    since = timezone.localdate() - timedelta(days=RATE_UP_DAYS)
    out: dict[int, rate_selectors.RateJump] = {}
    for jump in rate_selectors.rate_jumps(since, latest_only=True):  # newest first
        out.setdefault(jump.variant_id, jump)
    return out


def purchase_jumps(purchase_id: int, purchase_date: date) -> dict[int, rate_selectors.RateJump]:
    """Jumps of the lots of one purchase, by variant id."""
    return {
        j.variant_id: j for j in rate_selectors.rate_jumps(purchase_date, purchase_id=purchase_id)
    }
