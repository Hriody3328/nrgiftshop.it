"""The stock ledger as a report (plan-029 B): display rows for the page and its document, and the
Excel sheet. `selectors.stock_ledger` owns the numbers; this puts words and links on them.

`owner` decides which selector is read: staff rows never hold a cost, a note or a purchase return
number, so no template can leak one (D3)."""

from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.core.xlsx_export import Col, Head, Sheet, Table, Tone
from apps.shop.selectors import get_settings
from apps.stock.selectors import purchases as purchase_selectors
from apps.stock.selectors import stock_ledger as selectors

from . import texts
from .present import dress

PDF_MAX_ROWS = 250  # measured: about 8 s here for 250, 16 s for 500; gunicorn stops at 30 s
XLSX_MAX_ROWS = 10_000

TYPE_LABELS = {
    "purchase": gettext_lazy("Purchase"),
    "sale": gettext_lazy("Sale"),
    "sales_return": gettext_lazy("Sales return"),
    "purchase_return": gettext_lazy("Purchase return"),
    "adjustment": gettext_lazy("Adjustment"),
    "damaged": gettext_lazy("Damaged"),
}
TYPE_ICONS = {
    "purchase": "cart",
    "sale": "receipt",
    "sales_return": "undo",
    "purchase_return": "truck",
    "adjustment": "sliders",
    "damaged": "alert",
}


def read(
    f: selectors.Filters, *, owner: bool, page: int = 1, per_page: int, newest: bool = False
) -> selectors.StockLedger:
    select = selectors.ledger_with_cost if owner else selectors.ledger
    return select(f, page=page, per_page=per_page, newest=newest)


def _url(row: selectors.StockLedgerRow) -> str:
    if row.purchase_id:
        return reverse("portal:purchase_detail", kwargs={"purchase_id": row.purchase_id})
    if row.customer_return_number:
        return reverse("portal:return_detail", kwargs={"number": row.customer_return_number})
    if row.order_number:
        return reverse("portal:order_detail", kwargs={"number": row.order_number})
    if row.purchase_return_id:  # owner rows only: its page is the owner's
        return reverse(
            "portal:purchase_return_detail", kwargs={"return_id": row.purchase_return_id}
        )
    return ""


def _rate(row: selectors.StockLedgerRow) -> tuple[Decimal | None, str]:
    """The rate and the small words after it."""
    if row.sale_price is not None:
        return row.sale_price, _("sale price")
    if row.cost is not None:
        words = _("incl. IVA") if row.cost_includes_vat else _("excl. IVA")
        if row.cost_is_average:
            words = f"{_('avg')} · {words}"
        return row.cost, words
    if row.cost_is_average:  # lots with and without IVA have no common rate
        return None, _("mixed IVA")
    return None, ""


def _name(variant: dict[str, Any] | None) -> str:
    if variant is None:
        return ""
    return f"{variant['name']} · {variant['label']}" if variant["label"] else variant["name"]


def present(rows: Iterable[selectors.StockLedgerRow]) -> list[dict[str, Any]]:
    rows = list(rows)
    found = purchase_selectors.variants_by_ids({r.variant_id for r in rows})
    variants = {v["variant_id"]: dress(v) for v in found}
    out = []
    for r in rows:
        variant = variants.get(r.variant_id)
        rate, rate_note = _rate(r)
        booked = timezone.localtime(r.at).date()
        out.append(
            {
                "r": r,
                "type": texts.kind_label(r.kind),
                "icon": TYPE_ICONS.get(r.type, "layers"),
                "reason": texts.reason_label(r.reason),
                "url": _url(r),
                "dated": r.doc_date if r.doc_date and r.doc_date != booked else None,
                "variant": _name(variant),
                "variant_label": variant["label"] if variant else "",
                "sku": variant["sku"] if variant else "",
                "rate": rate,
                "rate_note": rate_note,
                "by": r.by or _("System"),
            }
        )
    return out


def document(
    led: selectors.StockLedger, head: dict[str, Any], *, owner: bool, newest: bool = False
) -> dict[str, Any]:
    """Context of the rows, for the page and for the document. `head` says what was asked:
    title, range, filters in words, `has_balance`, `filtered`, `many_variants`."""
    rows = present(led.rows)
    cut = newest and led.count > len(rows)
    has_damaged = bool(led.total_damaged) or any(r.damaged for r in led.rows)
    brought = None
    if head["has_balance"] and not head["filtered"] and rows and (led.page > 1 or cut):
        first = led.rows[0]
        brought = (first.balance or 0) - first.qty
    return {
        "shop_name": get_settings().shop_name,
        "printed_at": timezone.now(),
        "led": led,
        "rows": rows,
        "brought": brought,
        "columns": 7 + has_damaged,
        "cut": cut,
        "shown": len(rows),
        "is_owner": owner,
        "show_variant": head["many_variants"],
        "has_damaged": has_damaged,
        **head,
    }


def sheet(d: dict[str, Any]) -> Sheet:
    owner, balance, variant = d["is_owner"], d["has_balance"], d["show_variant"]
    cols = [
        Col(_("Date"), "datetime", 17),
        Col(_("Type"), "text", 24),
        Col(_("Transaction"), "text", 20),
        Col(_("Dated"), "date", 12),
        Col(_("Customer / supplier"), "text", 28),
    ]
    if variant:
        cols += [Col(_("Product"), "text", 34), Col(_("SKU"), "text", 16)]
    cols.append(Col(_("Sale price"), "money", 12))
    if owner:
        cols += [Col(_("Cost"), "money", 12), Col(_("Cost note"), "text", 18)]
    cols += [
        Col(_("In"), "int", 9, "in"),
        Col(_("Out"), "int", 9, "out"),
        Col(_("Damaged"), "int", 10),
    ]
    if balance:
        cols.append(Col(_("Balance"), "int", 11, "strong"))
    cols += [Col(_("Reason"), "text", 16), Col(_("By"), "text", 22, "muted")]
    if owner:
        cols.append(Col(_("Note"), "text", 40, "muted"))
    led, body = d["led"], []
    for x in d["rows"]:
        r = x["r"]
        row = [r.at, x["type"], r.number, x["dated"], r.party]
        if variant:
            row += [x["variant"], x["sku"]]
        row.append(r.sale_price)
        if owner:
            row += [r.cost, "" if r.sale_price is not None else x["rate_note"]]
        row += [r.qty_in or None, r.qty_out or None, r.damaged or None]
        if balance:
            row.append(r.balance)
        row += [x["reason"], x["by"]]
        if owner:
            row.append(r.note)
        body.append(row)
    total: list[Any] = [None, _("Total of the rows shown") if d["filtered"] else _("Total")]
    total += [""] * (len(cols) - 2)
    first = next(i for i, c in enumerate(cols) if c.header == _("In"))
    total[first : first + 3] = [led.total_in, led.total_out, led.total_damaged]
    line = [d["title"], d["range_label"], d["filter_words"]]
    if balance and d["filtered"]:
        line.append(_("Opening and closing count all movements, hidden rows too"))
    figures: list[tuple[str, int, Tone]] = []
    if balance:
        figures.append((_("Opening stock"), led.opening, ""))
    figures += [(_("In"), led.total_in, "in"), (_("Out"), led.total_out, "out")]
    if balance:
        figures.append((_("Closing stock"), led.closing, "strong"))
    if d["has_damaged"]:
        figures.append((_("Damaged"), led.total_damaged, ""))
    head = Head(_("Stock ledger"), "  ·  ".join(x for x in line if x), figures)
    return Sheet(_("Stock ledger"), [head, Table(cols, body, total=total)], landscape=True)
