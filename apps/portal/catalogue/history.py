"""The change log of one product as timeline entries (history and price-change dialogs and pages).

The log stores ids, SKUs, prices and field names only; this module gives each row an icon, a colour,
a short title and readable field names. The Activity page prints the same rows as one line
(`tables.describe_activity`)."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.urls import reverse
from django.utils.functional import Promise
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.audit.models import ActivityLog
from apps.catalogue import price_history

from . import price_report, tables

KINDS: tuple[tuple[str, str | Promise, str], ...] = (
    ("", gettext_lazy("All"), "history"),
    ("price", gettext_lazy("Prices"), "cash"),
    ("product", gettext_lazy("Product"), "gift"),
    ("variant", gettext_lazy("Variants"), "layers"),
    ("photo", gettext_lazy("Photos"), "image"),
)

# action -> (icon, tone); the tones are the .ph-t-* colours of products.css
_LOOKS = {
    "product_created": ("plus", "new"),
    "product_duplicated": ("layers", "new"),
    "product_activated": ("store", "on"),
    "product_deactivated": ("pause", "off"),
    "product_updated": ("pencil", "edit"),
    "price_changed": ("cash", "price"),
    "variant_created": ("plus", "new"),
    "variant_activated": ("store", "on"),
    "variant_deactivated": ("pause", "off"),
    "variant_updated": ("pencil", "edit"),
    "variant_deleted": ("minus", "gone"),
    "option_added": ("plus", "new"),
    "option_updated": ("pencil", "edit"),
    "option_removed": ("minus", "gone"),
    "value_added": ("plus", "new"),
    "value_renamed": ("pencil", "edit"),
    "value_moved": ("swap", "edit"),
    "value_removed": ("minus", "gone"),
    "image_added": ("image", "new"),
    "image_updated": ("image", "edit"),
    "image_moved": ("swap", "edit"),
    "image_removed": ("minus", "gone"),
}

_FIELDS = {
    "name_it": gettext_lazy("Name (IT)"),
    "name_en": gettext_lazy("Name (EN)"),
    "short_it": gettext_lazy("Short text (IT)"),
    "short_en": gettext_lazy("Short text (EN)"),
    "description_it": gettext_lazy("Description (IT)"),
    "description_en": gettext_lazy("Description (EN)"),
    "contents_it": gettext_lazy("Contents (IT)"),
    "contents_en": gettext_lazy("Contents (EN)"),
    "origin_it": gettext_lazy("Origin (IT)"),
    "origin_en": gettext_lazy("Origin (EN)"),
    "slug_it": gettext_lazy("Web address (IT)"),
    "slug_en": gettext_lazy("Web address (EN)"),
    "value_it": gettext_lazy("Name (IT)"),
    "value_en": gettext_lazy("Name (EN)"),
    "alt_it": gettext_lazy("Text (IT)"),
    "alt_en": gettext_lazy("Text (EN)"),
    "is_new": gettext_lazy("New tag"),
    "is_bestseller_pin": gettext_lazy("Bestseller tag"),
    "returnable": gettext_lazy("Returns"),
    "category": gettext_lazy("Category"),
    "occasions": gettext_lazy("Occasions"),
    "recipients": gettext_lazy("Recipients"),
    "sku": gettext_lazy("SKU"),
    "weight_g": gettext_lazy("Weight"),
    "image": gettext_lazy("Photo"),
    "low_stock_threshold": gettext_lazy("Low-stock warning"),
    "value1": gettext_lazy("Option 1"),
    "value2": gettext_lazy("Option 2"),
    "is_default": gettext_lazy("Default variant"),
}


@dataclass(frozen=True)
class Move:
    """A price that went from `old` to `new`; None = no price."""

    old: Decimal | None
    new: Decimal | None
    percent: str = ""

    @property
    def way(self) -> str:
        if self.old is None or self.new is None or self.old == self.new:
            return ""
        return "up" if self.new > self.old else "down"


@dataclass(frozen=True)
class Entry:
    at: datetime
    who: str
    icon: str
    tone: str
    title: str
    sku: str = ""
    fields: list[str] = field(default_factory=list)
    price: Move | None = None
    compare: Move | None = None
    source: str = ""
    source_url: str = ""


def _amount(raw: Any) -> Decimal | None:
    try:
        return Decimal(str(raw)) if raw not in (None, "") else None
    except InvalidOperation:
        return None


def _move(old: Decimal | None, new: Decimal | None) -> Move | None:
    return None if old == new else Move(old, new, price_report.percent_of(old, new))


def _source(data: dict[str, Any]) -> str:
    """Where a price change came from; "" for rows logged before that was recorded."""
    source = data.get("source")
    kind = source.get("kind") if isinstance(source, dict) else None
    if data.get("bulk"):
        kind = "bulk"
    if not isinstance(kind, str) or kind not in price_report.SOURCE_LABELS:
        return ""
    ref = source.get("ref") if isinstance(source, dict) and kind == "purchase" else ""
    return f"{price_report.SOURCE_LABELS[kind]} {ref or ''}".strip()


def of_log(entry: ActivityLog) -> Entry:
    data: dict[str, Any] = entry.data or {}
    name = entry.action.removeprefix("catalogue.")
    icon, tone = _LOOKS.get(name, ("history", "off"))
    base: dict[str, Any] = {
        "at": entry.at,
        "who": tables.actor_label(entry),
        "icon": icon,
        "tone": tone,
        "sku": str(data.get("sku") or ""),
    }
    if name == "price_changed":
        return Entry(
            title=_("Price changed"),
            price=_move(_amount(data.get("old")), _amount(data.get("new"))),
            compare=_move(_amount(data.get("compare_at_old")), _amount(data.get("compare_at_new"))),
            source=_source(data),
            **base,
        )
    titles = {"product_updated": _("Product changed"), "variant_updated": _("Variant changed")}
    names = [str(_FIELDS.get(str(f), f)) for f in data.get("fields", [])]
    title = titles.get(name) or tables.action_title(entry.action)
    return Entry(title=title, fields=names, **base)


def of_prices(rows: Iterable[dict[str, Any]]) -> list[Entry]:
    """The rows of `price_report.present` (one product) as entries."""
    return [
        Entry(
            at=x["c"].at,
            who=x["by"],
            icon=x["icon"],
            tone="price",
            title=x["variant"] or _("Price changed"),
            sku=x["c"].sku,
            price=_move(x["c"].old, x["c"].new),
            compare=_move(x["c"].compare_old, x["c"].compare_new),
            source=""
            if x["c"].source == price_history.NOT_RECORDED
            else f"{x['source']} {x['c'].purchase_number}".strip(),
            source_url=x["purchase_url"],
        )
        for x in rows
    ]


def filters(product_id: int, active: str) -> list[dict[str, Any]]:
    base = reverse("portal:product_history", kwargs={"product_id": product_id})
    return [
        {"key": key, "label": label, "icon": icon, "on": key == active, "url": f"{base}?kind={key}"}
        for key, label, icon in KINDS
    ]
