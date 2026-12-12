"""Pure shop rules: no database, no Django models (plan-017 A4)."""

from decimal import ROUND_HALF_UP, Decimal


def deposit_for(
    total: Decimal, *, pct: int, minimum: Decimal, full_below: Decimal = Decimal("0")
) -> Decimal:
    """min(total, max(pct of total, minimum)); a total at or below `full_below` is paid in full
    (`full_below` of 0 turns that off)."""
    if full_below > 0 and total <= full_below:
        return total
    pct_part = (total * pct / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return min(total, max(pct_part, minimum))
