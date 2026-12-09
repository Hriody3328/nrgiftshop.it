from decimal import Decimal
from typing import Any

from django import template
from django.utils.translation import get_language

from apps.core.money import quantize_money

register = template.Library()


def _lang(lang: str | None) -> str:
    code = (lang or get_language() or "it")[:2].lower()
    return code if code in ("it", "en") else "it"


@register.filter
def money(value: Decimal | int | str | None, lang: str | None = None) -> str:
    """IT `€ 1.240,00`, EN `€1,240.00`. Empty for None / blank. Never uses float."""
    if value is None or value == "":
        return ""
    amount = quantize_money(value)
    sign = "-" if amount < 0 else ""
    text = f"{abs(amount):,.2f}"  # 1,240.00
    if _lang(lang) == "en":
        return f"{sign}€{text}"
    swapped = text.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{sign}€ {swapped}"


@register.filter
def tr(obj: Any, field: str, lang: str | None = None) -> str:
    """`{{ product|tr:"name" }}` -> name_<lang>, falling back to Italian when empty."""
    code = _lang(lang)
    if code != "it":
        text = getattr(obj, f"{field}_{code}", "")
        if text:
            return str(text)
    return str(getattr(obj, f"{field}_it", "") or "")
