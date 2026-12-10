from decimal import Decimal
from typing import Any

from django import template
from django.utils.translation import get_language

from apps.core.money import format_eur

register = template.Library()


def _lang(lang: str | None) -> str:
    code = (lang or get_language() or "it")[:2].lower()
    return code if code in ("it", "en") else "it"


@register.filter
def money(value: Decimal | int | str | None, lang: str | None = None) -> str:
    """`€1,240.00` in every language (see core.money.format_eur). `lang` is accepted and ignored,
    so older templates that pass it keep working. Empty for None / blank. Never uses float."""
    if value is None or value == "":
        return ""
    return format_eur(value)


@register.filter
def tr(obj: Any, field: str, lang: str | None = None) -> str:
    """`{{ product|tr:"name" }}` -> name_<lang>, falling back to Italian when empty."""
    code = _lang(lang)
    if code != "it":
        text = getattr(obj, f"{field}_{code}", "")
        if text:
            return str(text)
    return str(getattr(obj, f"{field}_it", "") or "")
