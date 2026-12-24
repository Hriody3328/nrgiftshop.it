"""Offer rules (plan-010): pure functions, no database, no clock.

`offer_price` (OF2), the status window (OF1), the line guard (OF3) and `split_line` (OF7-OF9).
Money is `Decimal`, 2 places, ROUND_HALF_UP. `OfferProvider.quote` only wires facts to these.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from apps.core.money import quantize_money
from apps.orders.pricing import QuoteLine

from .offer_models import DiscountType

CENT = Decimal("0.01")
HUNDRED = Decimal(100)
MAX_PCT = Decimal("99.99")

SPLIT_LEFT = "left"  # the offer qty left ran out: the rest is charged at the normal price
SPLIT_MAX = "max"  # the per-order maximum: the rest is charged at the normal price

SCHEDULED, ACTIVE, ENDED = "scheduled", "active", "ended"


@dataclass(frozen=True)
class OfferFact:
    """What the provider may read about one active offer line (OF12). Frozen, no queries."""

    variant_id: int
    offer_line_id: int
    offer_id: int
    discount_type: str
    value: Decimal
    left: int  # offer_qty - reserved - sold, as read
    max_per_order: int | None
    stamp: str  # the line's `updated_at.isoformat()` (OF13)
    starts_at: datetime
    ends_at: datetime


def offer_price(price: Decimal, discount_type: str, value: Decimal) -> Decimal:
    """OF2. `pct`: price x (100 - v) / 100; `amount`: price - v; `fixed`: v. Not range-checked
    (see `price_problem`): an `amount` above the price gives a negative number here."""
    if discount_type == DiscountType.PERCENT:
        return quantize_money(price * (HUNDRED - value) / HUNDRED)
    if discount_type == DiscountType.AMOUNT:
        return quantize_money(price - value)
    if discount_type == DiscountType.FIXED:
        return quantize_money(value)
    raise ValueError(f"unknown discount type {discount_type!r}")


def pct_of(list_price: Decimal, price: Decimal) -> int:
    """The "-N %" badge: the saving as a whole percentage of `list_price` (0 when none)."""
    if list_price <= 0 or price >= list_price:
        return 0
    return int(((list_price - price) / list_price * HUNDRED).quantize(Decimal(1), ROUND_HALF_UP))


def usable(price: Decimal | None, offered: Decimal) -> bool:
    """OF3: the offer price is at least one cent and below the price it is based on."""
    return price is not None and CENT <= offered < price


def value_problem(discount_type: str, value: Decimal) -> str | None:
    """OF3 bounds of the value alone: "pct" 0.01-99.99, "amount" > 0, "fixed" >= 0.01. None = ok."""
    if discount_type == DiscountType.PERCENT:
        return None if CENT <= value <= MAX_PCT else "pct_range"
    if discount_type == DiscountType.AMOUNT:
        return None if value > 0 else "amount_range"
    if discount_type == DiscountType.FIXED:
        return None if value >= CENT else "fixed_range"
    return "type"


def status_at(starts_at: datetime, ends_at: datetime, now: datetime) -> str:
    """OF1: scheduled / active / ended. Never stored."""
    if now < starts_at:
        return SCHEDULED
    if now < ends_at:
        return ACTIVE
    return ENDED


def in_window(starts_at: datetime, ends_at: datetime, now: datetime) -> bool:
    return starts_at <= now < ends_at


def effective_qty(fact: OfferFact, qty: int) -> int:
    """OF7: how many of `qty` units get the offer price (0 = none)."""
    n = min(fact.left, qty)
    if fact.max_per_order is not None:
        n = min(n, fact.max_per_order)
    return max(n, 0)


def split_line(line: QuoteLine, fact: OfferFact, now: datetime) -> list[QuoteLine]:
    """OF8: one error-free base line becomes [offer part, normal part] (or only the offer part
    when every unit is covered), or stays [line] when the offer does not apply (window closed,
    nothing left, or the price guard of OF3: the owner changed the price after the offer was
    saved). The offer part's `list_price` is the normal price the discount is based on."""
    if line.error is not None or not in_window(fact.starts_at, fact.ends_at, now):
        return [line]
    base = line.unit_price
    offered = offer_price(base, fact.discount_type, fact.value)
    if not usable(base, offered):
        return [line]
    n = effective_qty(fact, line.qty)
    if n <= 0:
        return [line]
    split = ""
    if n < line.qty:
        split = (
            SPLIT_MAX
            if fact.max_per_order is not None and fact.max_per_order < fact.left
            else SPLIT_LEFT
        )
    part = replace(
        line,
        qty=n,
        list_price=base,
        unit_price=offered,
        line_total=quantize_money(offered * n),
        on_offer=True,
        offer_line_id=fact.offer_line_id,
        offer_split=split,
    )
    if n == line.qty:
        return [part]
    rest = line.qty - n
    # the gift note stays on the offer part (it is one gift); the wrap flag is on both parts
    normal = replace(line, qty=rest, line_total=quantize_money(base * rest), gift_note="")
    return [part, normal]
