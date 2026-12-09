from decimal import ROUND_HALF_UP, Decimal

_TWO_PLACES = Decimal("0.01")


def quantize_money(value: Decimal | int | str) -> Decimal:
    """Round to 2 places, half up. Floats are refused (binary rounding errors)."""
    if isinstance(value, float):
        raise TypeError("Use Decimal, int or str for money, not float")
    return Decimal(value).quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
