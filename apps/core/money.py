from decimal import ROUND_HALF_UP, Decimal

_TWO_PLACES = Decimal("0.01")
MAX_AMOUNT = Decimal(10**8)  # exclusive upper bound for any amount a form or service accepts


def quantize_money(value: Decimal | int | str) -> Decimal:
    """Round to 2 places, half up. Floats are refused (binary rounding errors)."""
    if isinstance(value, float):
        raise TypeError("Use Decimal, int or str for money, not float")
    return Decimal(value).quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def format_eur(value: Decimal | int | str) -> str:
    """The one way an amount is shown, in every language: euro sign, English digits, `€1,240.00`
    (negative `-€5.00`). Owner rule 2026-12-10: amounts are English and in euro."""
    amount = quantize_money(value)
    sign = "-" if amount < 0 else ""
    return f"{sign}€{abs(amount):,.2f}"
