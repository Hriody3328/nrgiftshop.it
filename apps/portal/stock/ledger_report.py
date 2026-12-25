"""The supplier ledger as a report (plan-025): the data of its document (a page for the frame, the
range up to a cap for the PDF) and its Excel sheet (every row). All of it is money: owner only,
checked by the views.

Thin over `selectors.supplier_ledger`, which owns the numbers: this turns rows into display data.
"""

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils.translation import gettext as _

from apps.core.xlsx_export import Col, Info, Sheet, Table
from apps.shop.selectors import get_settings
from apps.stock.models import SupplierPayMethod
from apps.stock.selectors import supplier_ledger as selectors

# The PDF holds at most this many rows (the newest of the range, read with an SQL limit). Measured
# with WeasyPrint on a developer PC, so that a render stays under about 10 s inside gunicorn's
# 30 s timeout.
PDF_MAX_ROWS = 500
_ALL_ROWS = 1_000_000
_METHODS = dict(SupplierPayMethod.choices)
_ZERO = Decimal("0.00")


def _type_label(row: selectors.LedgerRow) -> str:
    """The row's type in words (document and Excel): a return or a refund is never a "Payment"."""
    if row.kind == "purchase":
        return _("Purchase")
    if row.kind == "return":
        return _("Purchase return")
    if row.kind == "refund":
        return _("Refund received")
    if row.src == "header" and row.origin == "overpaid":
        return _("Credit (overpaid purchase)")
    return _("Payment")


def _present(row: selectors.LedgerRow) -> dict[str, Any]:
    method = _METHODS.get(row.method, row.method)
    return {
        "r": row,
        "method": str(method) if method else "",
        "label": _("Credit") if row.origin == "overpaid" else _type_label(row),
        "plus": row.adds,
        "show_method": row.kind in ("payment", "refund") and bool(method),
        "bal_abs": abs(row.balance),
        "bal_credit": row.balance < 0,
    }


def _ledger(
    supplier_id: int,
    date_from: date | None,
    date_to: date | None,
    voided: bool,
    *,
    page: int = 1,
    per_page: int,
    newest: int | None = None,
) -> selectors.Ledger:
    return selectors.ledger_with_cost(
        supplier_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        show_voided=voided,
        per_page=per_page,
        newest=newest,
    )


def _data(
    supplier: dict[str, Any],
    ledger: selectors.Ledger,
    rows: list[selectors.LedgerRow],
    date_from: date | None,
    date_to: date | None,
    voided: bool,
    *,
    skipped: bool,
    capped: bool = False,
) -> dict[str, Any]:
    """`skipped`: older rows of the range come before `rows`, so the line above them is the
    balance brought forward, not the opening balance."""
    start: dict[str, Any] | None = None
    if rows and skipped:
        first = rows[0]
        effect = _ZERO if first.voided else first.debit - first.credit
        start = {
            "label": _("Balance brought forward"),
            "date": first.date,
            "balance": first.balance - effect,
        }
    elif date_from:
        start = {"label": _("Opening balance"), "date": date_from, "balance": ledger.opening}
    if start:
        start["abs"] = abs(start["balance"])
    return {
        "shop_name": get_settings().shop_name,
        "supplier": supplier,
        "ledger": ledger,
        "rows": [_present(row) for row in rows],
        "start": start,
        "date_from": date_from,
        "date_to": date_to,
        "voided": voided,
        "has_filters": bool(date_from or date_to or voided),
        "capped": capped,
        "shown": len(rows),
        "partial": capped or ledger.pages > 1,
        "opening_abs": abs(ledger.opening),
        "closing_abs": abs(ledger.closing),
    }


def ledger_data(
    supplier: dict[str, Any],
    *,
    date_from: date | None,
    date_to: date | None,
    voided: bool,
    page: int = 1,
) -> dict[str, Any]:
    """One page of rows (the viewer and its document); the totals cover the whole range."""
    per_page = selectors.PER_PAGE
    ledger = _ledger(supplier["id"], date_from, date_to, voided, page=page, per_page=per_page)
    return _data(supplier, ledger, ledger.rows, date_from, date_to, voided, skipped=ledger.page > 1)


def ledger_pdf_data(
    supplier: dict[str, Any], *, date_from: date | None, date_to: date | None, voided: bool
) -> dict[str, Any]:
    """The whole range; above `PDF_MAX_ROWS` only the newest rows (never more are read), and the
    document says so."""
    ledger = _ledger(
        supplier["id"], date_from, date_to, voided, per_page=PDF_MAX_ROWS, newest=PDF_MAX_ROWS
    )
    capped = ledger.row_count > len(ledger.rows)
    return _data(
        supplier, ledger, ledger.rows, date_from, date_to, voided, skipped=capped, capped=capped
    )


def ledger_xlsx_data(
    supplier: dict[str, Any], *, date_from: date | None, date_to: date | None, voided: bool
) -> dict[str, Any]:
    """Every row of the range."""
    ledger = _ledger(supplier["id"], date_from, date_to, voided, per_page=_ALL_ROWS)
    return _data(supplier, ledger, ledger.rows, date_from, date_to, voided, skipped=False)


def _sheet_type(row: selectors.LedgerRow, method: str) -> str:
    label = _type_label(row)
    if method and row.kind in ("payment", "refund"):
        label = f"{label} ({method})"
    return f"{label} ({_('voided')})" if row.voided else label


def _sheet_ref(row: selectors.LedgerRow) -> str:
    if row.kind in ("purchase", "return"):
        return row.number or ""
    if row.src == "single":
        return f"{row.number} · {row.reference}" if row.reference else (row.number or "")
    return row.reference  # the method is already in the Type column


def ledger_sheet(d: dict[str, Any]) -> Sheet:
    """The sheet of `ledger_xlsx_data`: the opening balance above the table (with a start date,
    so that sorting the table never moves it), the rows, the total."""
    cols = [
        Col(_("Date"), "date", 12),
        Col(_("Type"), "text", 34),
        Col(_("No. / Ref"), "text", 28),
        Col(_("Invoice no."), "text", 18),
        Col(_("Owed (+)"), "money", 14),
        Col(_("Paid / returned (\u2212)"), "money", 22),
        Col(_("Balance"), "money", 14),
    ]
    ledger = d["ledger"]
    rows: list[list[Any]] = []
    for x in d["rows"]:
        row = x["r"]
        rows.append(
            [
                row.date,
                _sheet_type(row, x["method"]),
                _sheet_ref(row),
                row.invoice_ref,
                row.debit if row.adds else None,
                None if row.adds else row.credit,
                row.balance,
            ]
        )
    total = [None, _("Total"), "", "", ledger.total_debit, ledger.total_credit, ledger.closing]
    table = Table(cols, rows, total=total)
    if not d["date_from"]:
        return Sheet(_("Supplier ledger"), [table])
    opening = Info([(_("From"), d["date_from"]), (_("Opening balance"), ledger.opening)])
    return Sheet(_("Supplier ledger"), [opening, table])
