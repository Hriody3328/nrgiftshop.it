"""Live fields: `[token]` in a page body or FAQ answer shows the current shop setting (plan-009).

`render` runs on **sanitised** HTML and replaces tokens in its text parts only, so a token inside
an attribute is never touched.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from django.utils.html import escape, format_html
from django.utils.safestring import SafeString, mark_safe

from apps.core.money import format_eur
from apps.shop.models import ShopSettings


@dataclass(frozen=True)
class Token:
    name: str
    label: str
    kind: str  # text | money | int | percent | link | multiline


TOKENS: tuple[Token, ...] = (
    Token("shop_name", "Shop name", "text"),
    Token("legal_name", "Legal name", "text"),
    Token("vat_number", "VAT number (P.IVA)", "text"),
    Token("address", "Address", "text"),
    Token("email", "Email", "link"),
    Token("phone", "Phone", "link"),
    Token("opening_hours", "Opening hours", "multiline"),
    Token("pay_later_limit", "Pay-later limit", "money"),
    Token("deposit_min", "Minimum deposit", "money"),
    Token("deposit_full_below", "Pay in full below", "money"),
    Token("free_shipping_threshold", "Free shipping from", "money"),
    Token("deposit_pct", "Deposit percentage", "percent"),
    Token("ab_expiry_minutes", "Minutes reserved while paying", "int"),
    Token("c_expiry_hours", "Hours reserved for pay later", "int"),
    Token("return_window_days", "Return window (days)", "int"),
)
TOKEN_RE = re.compile(r"\[([a-z_]{2,40})\]")

_NAMES = frozenset(t.name for t in TOKENS)
_TAGS = re.compile(r"(<[^>]*>)")
_LINK_TAG = re.compile(r"</?a\b[^>]*>")


def _money(value: Decimal | None) -> str:
    return "" if value is None else str(escape(format_eur(value)))


def _address(shop: ShopSettings) -> str:
    city = " ".join(p for p in (shop.address_cap, shop.address_city) if p)
    if city and shop.address_province:
        city = f"{city} ({shop.address_province})"
    return ", ".join(p for p in (shop.address_street, city) if p)


def values_for(shop: ShopSettings, lang: str) -> dict[str, str]:
    """An escaped HTML snippet per token; "" when the setting is empty."""
    hours = (shop.opening_hours_en if lang == "en" else "") or shop.opening_hours_it
    dial = "".join(c for c in shop.phone if c.isdigit() or c == "+")
    text = {
        "shop_name": shop.shop_name,
        "legal_name": shop.legal_name or shop.shop_name,
        "vat_number": shop.vat_number,
        "address": _address(shop),
        "deposit_pct": f"{shop.deposit_pct}%",
        "ab_expiry_minutes": str(shop.ab_expiry_minutes),
        "c_expiry_hours": str(shop.c_expiry_hours),
        "return_window_days": str(shop.return_window_days),
    }
    values = {name: str(escape(value)) for name, value in text.items()}
    values["email"] = (
        str(format_html('<a href="mailto:{}">{}</a>', shop.email, shop.email)) if shop.email else ""
    )
    values["phone"] = (
        str(format_html('<a href="tel:{}">{}</a>', dial, shop.phone)) if shop.phone else ""
    )
    values["opening_hours"] = "<br>".join(str(escape(line)) for line in hours.splitlines())
    values["pay_later_limit"] = _money(shop.pay_later_limit)
    values["deposit_min"] = _money(shop.deposit_min)
    values["deposit_full_below"] = _money(shop.deposit_full_below)
    values["free_shipping_threshold"] = _money(shop.free_shipping_threshold)
    return values


def render(html: str, values: Mapping[str, str]) -> SafeString:
    """`html` (sanitised) with the known tokens in its text replaced. Inside a link the value is
    plain text, so no link is ever nested. Unknown tokens stay as typed."""
    parts = _TAGS.split(html)
    in_link = False
    for at, part in enumerate(parts):
        if at % 2:  # a tag
            if part == "<a>" or part.startswith("<a "):
                in_link = True
            elif part == "</a>":
                in_link = False
            continue

        def value_of(match: re.Match[str], plain: bool = in_link) -> str:
            value = values.get(match[1])
            if value is None:
                return match[0]
            return _LINK_TAG.sub("", value) if plain else value

        parts[at] = TOKEN_RE.sub(value_of, part)
    # both sides are safe: sanitised HTML and the escaped snippets of values_for
    return mark_safe("".join(parts))  # noqa: S308


def unknown(html: str) -> list[str]:
    """Names in `[...]` in the text that are not live fields, in order, each once."""
    found: dict[str, None] = {}
    for part in _TAGS.split(html)[::2]:
        for name in TOKEN_RE.findall(part):
            if name not in _NAMES:
                found[name] = None
    return list(found)
