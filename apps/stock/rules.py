"""Pure stock rules: no queries, no writes. Selectors and services call them."""

from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from django.conf import settings

from apps.accounts.actors import is_owner, is_portal_user
from apps.core.money import quantize_money

StockState = Literal["never", "out", "low", "ok"]

_ONE_DECIMAL = Decimal("0.1")


def _edit_hours() -> int:
    return int(settings.STOCK_PURCHASE_EDIT_HOURS)


def edit_window_open(
    created_by_id: int | None, created_at: datetime, user: object, now: datetime
) -> bool:
    """The owner may edit any time; staff only their own purchase, for 24 h after creation."""
    if is_owner(user):
        return True
    if not is_portal_user(user) or created_by_id is None:
        return False
    if getattr(user, "pk", None) != created_by_id:
        return False
    return now < created_at + timedelta(hours=_edit_hours())


def can_see_purchase_costs(
    created_by_id: int | None, created_at: datetime, user: object, now: datetime
) -> bool:
    """D3: the owner, or the author inside the edit window."""
    return edit_window_open(created_by_id, created_at, user, now)


def margin_pct(price: Decimal | None, cost: Decimal | None) -> Decimal | None:
    """(price - cost) / price in percent, one decimal, half up. None without a usable price."""
    if price is None or cost is None or price <= 0:
        return None
    return ((price - cost) * 100 / price).quantize(_ONE_DECIMAL, rounding=ROUND_HALF_UP)


def suggested_price(
    price: Decimal | None, old_cost: Decimal | None, new_cost: Decimal | None
) -> Decimal | None:
    """The price that keeps the old margin %. Only when the cost went up and a price exists."""
    if price is None or old_cost is None or new_cost is None:
        return None
    if old_cost <= 0 or new_cost <= old_cost or price <= 0:
        return None
    return quantize_money(price * new_cost / old_cost)


def is_rate_jump(old_cost: Decimal, new_cost: Decimal, pct: int | Decimal) -> bool:
    """New cost at least `pct` % above the old one. Old 0 -> any positive cost is a jump."""
    if new_cost <= 0:
        return False
    if old_cost == 0:
        return True
    return new_cost >= old_cost * (1 + Decimal(pct) / 100)


def stock_state(available: int, threshold: int, ever_stocked: bool) -> StockState:
    """Precedence: never > out > low > ok. Threshold 0 means "sold out" only."""
    if not ever_stocked:
        return "never"
    if available <= 0:
        return "out"
    if available <= threshold:
        return "low"
    return "ok"


# ---- supplier payments (plan-018) ------------------------------------------------------------

_ZERO = Decimal("0.00")


def payable(bill_total: Decimal | None, lines_total: Decimal) -> Decimal:
    """What the supplier is paid: the bill total when one is set, else the live lines total."""
    return lines_total if bill_total is None else bill_total


def pay_state(payable_amount: Decimal, paid: Decimal, *, tracked: bool) -> str:
    """The stored state: `untracked` before the first payment row of an old purchase, `paid` when
    the payments cover the amount to pay (an overpayment included), `partial`, else `unpaid`."""
    if not tracked:
        return "untracked"
    if paid >= payable_amount:
        return "paid"
    if paid > 0:
        return "partial"
    return "unpaid"


def due(payable_amount: Decimal, paid: Decimal) -> Decimal:
    """What is still to pay, never below zero."""
    return max(payable_amount - paid, _ZERO)


def overpaid(payable_amount: Decimal, paid: Decimal) -> Decimal:
    """What was paid above the amount to pay (an edit lowered the total), never below zero."""
    return max(paid - payable_amount, _ZERO)


# ---- supplier payments over several purchases (plan-020) -----------------------------------------


def spread_oldest_first(amount: Decimal, dues: Sequence[Decimal]) -> list[Decimal]:
    """Share `amount` over purchases listed oldest first: each gets min(its due, what is left)
    until the amount is used up; the rest get 0. A due at or below zero gets 0. What does not fit
    in any due stays unplaced (it becomes supplier credit). The portal JS applies the same rule."""
    left = max(amount, _ZERO)
    parts: list[Decimal] = []
    for owed in dues:
        part = min(max(owed, _ZERO), left)
        parts.append(part)
        left -= part
    return parts
