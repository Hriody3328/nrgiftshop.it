"""The price changes as a report (plan-029 C): display rows for the page, the editor's dialog, the
document and the Excel sheet. Owner only."""

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.catalogue.price_history import NOT_RECORDED, PriceChange
from apps.core.xlsx_export import Col, Head, Sheet, Table
from apps.portal.stock.present import label_of
from apps.shop.selectors import get_settings

PAGE_ROWS = 100
PDF_MAX_ROWS = 250  # measured: about 8 s here for 250, 16 s for 500; gunicorn stops at 30 s
XLSX_MAX_ROWS = 10_000

SOURCE_LABELS = {
    "product": gettext_lazy("Product page"),
    "purchase": gettext_lazy("Purchase"),
    "bulk": gettext_lazy("Bulk price"),
    "stock_card": gettext_lazy("Stock card"),
    "copy": gettext_lazy("Copied product"),
    "system": gettext_lazy("System"),
    NOT_RECORDED: gettext_lazy("Not recorded"),
}
SOURCE_ICONS = {
    "product": "gift",
    "purchase": "cart",
    "bulk": "percent",
    "stock_card": "stock",
    "copy": "layers",
    "system": "sliders",
    NOT_RECORDED: "clock",
}


def percent_of(old: Decimal | None, new: Decimal | None) -> str:
    """ "+10%" next to a changed price; "" when there is nothing to compare with."""
    if not old or new is None or old == new:
        return ""
    value = round((new - old) / old * 100, 1)
    return f"{value:+.1f}%".replace(".0%", "%")


def present(changes: Iterable[PriceChange]) -> list[dict[str, Any]]:
    out = []
    for c in changes:
        out.append(
            {
                "c": c,
                "product": c.product_en or c.product_it or _("Deleted product"),
                "product_url": reverse("portal:product_edit", kwargs={"product_id": c.product_id})
                if c.product_id
                else "",
                "variant": label_of(c.labels),
                "source": str(SOURCE_LABELS[c.source]),
                "icon": SOURCE_ICONS[c.source],
                "tone": c.source,
                "percent": percent_of(c.old, c.new),
                "purchase_url": reverse(
                    "portal:purchase_detail", kwargs={"purchase_id": c.purchase_id}
                )
                if c.purchase_id
                else "",
                "by": c.by or _("System"),
                "up": c.old is not None and c.new is not None and c.new > c.old,
                "down": c.old is not None and c.new is not None and c.new < c.old,
            }
        )
    return out


def document(
    changes: Iterable[PriceChange],
    head: dict[str, Any],
    *,
    count: int,
    page: int = 1,
    pages: int = 1,
) -> dict[str, Any]:
    """Context of the rows, for the page and for the document. `head`: title, range, filters."""
    rows = present(changes)
    return {
        "shop_name": get_settings().shop_name,
        "printed_at": timezone.now(),
        "rows": rows,
        "count": count,
        "shown": len(rows),
        "cut": pages == 1 and count > len(rows),
        "page_number": page,
        "page_count": pages,
        **head,
    }


def sheet(d: dict[str, Any]) -> Sheet:
    cols = [
        Col(_("Date"), "datetime", 17),
        Col(_("Product"), "text", 34),
        Col(_("Variant"), "text", 18),
        Col(_("SKU"), "text", 16),
        Col(_("Old price"), "money", 12),
        Col(_("New price"), "money", 12, "strong"),
        Col(_("Change"), "text", 10, "muted"),
        Col(_("Compare-at price before"), "money", 14),
        Col(_("Compare-at price after"), "money", 14),
        Col(_("Changed from"), "text", 16),
        Col(_("Purchase"), "text", 18),
        Col(_("By"), "text", 24, "muted"),
    ]
    body = [
        [
            x["c"].at,
            x["product"],
            x["variant"],
            x["c"].sku,
            x["c"].old,
            x["c"].new,
            x["percent"],
            x["c"].compare_old,
            x["c"].compare_new,
            x["source"],
            x["c"].purchase_number,
            x["by"],
        ]
        for x in d["rows"]
    ]
    line = "  ·  ".join(x for x in (d["title"], d["range_label"], d["filter_words"]) if x)
    head = Head(_("Price changes"), line)
    return Sheet(_("Price changes"), [head, Table(cols, body)], landscape=True)
