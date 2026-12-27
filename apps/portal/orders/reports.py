"""Presenters of the order reports (plan-025): packing slip, receipt and the Tax Free monthly list.

Each report is one dict (`*_data`, filtered by the viewer's role) that the document template,
the PDF and the Excel sheet (`*_sheet`) all read. Reads only."""

import re
from datetime import date
from typing import Any

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.xlsx_export import Col, Info, Sheet, Table
from apps.marketing import selectors as marketing_selectors
from apps.orders import customer_selectors
from apps.orders import portal_selectors as ps
from apps.orders.models import Order
from apps.orders.selectors import staff_order_view
from apps.shop import selectors as shop_selectors

from . import present, texts

_MONTH = re.compile(r"^([0-9]{4})-(0[1-9]|1[0-2])$")
_YEARS = range(2000, 2101)
# The Tax Free PDF holds at most this many records (the first of the month), so that a render
# stays well inside gunicorn's 30 s timeout; the Excel file has them all.
PDF_MAX_ROWS = 500


# --- packing slip ------------------------------------------------------------------------------
def slip_data(number: str) -> dict[str, Any] | None:
    """What to put in the box: no prices, the gift notes. None when there is no such order."""
    obj = Order.objects.select_related("user").filter(number=number).first()
    if obj is None or present.never_delivered(obj):
        return None
    view = staff_order_view(obj.pk)
    if view is None:
        return None
    order = view.order
    customer = present.customer_card(order, obj)
    return {
        "shop_name": shop_selectors.get_settings().shop_name,
        "number": order["number"],
        "created_at": order["created_at"],
        "delivery_label": texts.delivery_label(order["delivery_method"] or ""),
        "customer": {key: customer[key] for key in ("name", "address", "phone", "notes")},
        "lines": [
            {
                "name": present.pick(r["product_name_it"], r.get("product_name_en") or ""),
                "variant": present.pick(
                    r["variant_label_it"] or "", r.get("variant_label_en") or ""
                ),
                "sku": r["sku"],
                "qty": r["qty"],
                "gift_wrap": r["gift_wrap"],
                "gift_note": r["gift_note"],
            }
            for r in view.lines
        ],
    }


def slip_sheet(d: dict[str, Any]) -> Sheet:
    customer = d["customer"]
    head = [
        (_("Order"), d["number"]),
        (_("Date"), d["created_at"]),
        (_("Delivery"), d["delivery_label"]),
        (_("Customer"), customer["name"]),
        (_("Address"), ", ".join(customer["address"])),
        (_("Phone"), customer["phone"]),
        (_("Notes"), customer["notes"]),
    ]
    lines = Table(
        cols=[
            Col(_("Item"), width=36),
            Col(_("Option"), width=22),
            Col(_("SKU"), width=18),
            Col(_("Qty"), "int", 8),
            Col(_("Gift wrap"), "bool", 10),
            Col(_("Gift note"), width=44),
        ],
        rows=[
            [r["name"], r["variant"], r["sku"], r["qty"], r["gift_wrap"], r["gift_note"]]
            for r in d["lines"]
        ],
        freeze=False,
        autofilter=False,
    )
    return Sheet(d["number"], [Info([row for row in head if row[1]]), lines])


# --- receipt -----------------------------------------------------------------------------------
def receipt_data(number: str, *, owner: bool) -> dict[str, Any] | None:
    """The "documento non fiscale" of any order. A personal coupon code is masked for everyone but
    the owner. None when there is no such order."""
    order = Order.objects.filter(number=number).first()
    if order is None or present.never_delivered(order):
        return None
    receipt = customer_selectors.receipt_view(order)
    receipt["shop_name"] = receipt["shop"]["name"]
    receipt["coupon_code"] = marketing_selectors.order_code_for_viewer(
        receipt["coupon_code"], owner=owner
    )
    for row in receipt["payments"]:
        row["method_label"] = texts.method_label(row["method"])
        row["kind_label"] = texts.kind_label(row["kind"])
    return receipt


def receipt_sheet(d: dict[str, Any]) -> Sheet:
    shop = d["shop"]
    city = " ".join(p for p in (shop["cap"], shop["city"]) if p)
    if shop["province"]:
        city = f"{city} ({shop['province']})".strip()
    head = [
        (_("Shop"), shop["name"]),
        (_("Legal name"), shop["legal_name"]),
        (_("VAT"), shop["vat_number"]),
        (_("Address"), ", ".join(p for p in (shop["street"], city) if p)),
        (_("Phone"), shop["phone"]),
        (_("Email"), shop["email"]),
        (_("Order"), d["number"]),
        (_("Date"), d["created_at"]),
        (_("Customer"), d["name"]),
        (_("Document"), _("Non-fiscal document")),
    ]
    lines = Table(
        cols=[
            Col(_("Item"), width=36),
            Col(_("Option"), width=22),
            Col(_("Qty"), "int", 8),
            Col(_("Price"), "money", 14),
            Col(_("Total"), "money", 14),
        ],
        rows=[
            [r["name"], r["variant"], r["qty"], r["unit_price"], r["line_total"]]
            for r in d["lines"]
        ],
        freeze=False,
        autofilter=False,
    )
    totals: list[tuple[str, Any]] = [(_("Subtotal"), d["subtotal"])]
    if d["coupon_code"]:
        totals.append((_("Coupon"), d["coupon_code"]))
    if d["coupon_discount"]:
        totals.append((_("Coupon discount"), -d["coupon_discount"]))
    elif d["coupon_code"]:
        totals.append((_("Coupon benefit"), _("Free shipping")))
    totals.append((_("Shipping"), d["shipping_fee"]))
    if d["credits"]:
        totals.append((_("Credits"), -d["credits"]))
    totals += [(_("Total"), d["total"]), (_("Paid"), d["paid"]), (_("Balance"), d["balance"])]
    blocks: list[Info | Table] = [Info([row for row in head if row[1]]), lines, Info(totals)]
    if d["payments"]:
        blocks.append(
            Table(
                cols=[
                    Col(_("Date"), "datetime", 36),
                    Col(_("Type"), width=22),
                    Col(_("Method"), width=14),
                    Col(_("Amount"), "money", 14),
                ],
                rows=[
                    [p["created_at"], p["kind_label"], p["method_label"], p["amount"]]
                    for p in d["payments"]
                ],
                freeze=False,
                autofilter=False,
            )
        )
    return Sheet(d["number"], blocks)


# --- Tax Free monthly list ---------------------------------------------------------------------
def parse_month(raw: str) -> tuple[int, int]:
    """`YYYY-MM` (ASCII digits, years 2000-2100); anything else is this month."""
    match = _MONTH.match((raw or "").strip())
    if match and int(match.group(1)) in _YEARS:
        return int(match.group(1)), int(match.group(2))
    today = timezone.localdate()
    return today.year, today.month


def _month_label(year: int, month: int) -> str:
    return date_format(date(year, month, 1), "F Y")


def month_nav(year: int, month: int, today: date) -> dict[str, str]:
    """The month's label and its neighbours as "YYYY-MM"; "" where there is none to go to (out of
    range, or a month that has not started)."""
    prev = (year - 1, 12) if month == 1 else (year, month - 1)
    after = (year + 1, 1) if month == 12 else (year, month + 1)
    open_after = after <= (today.year, today.month) and after[0] in _YEARS
    return {
        "label": _month_label(year, month),
        "prev": f"{prev[0]}-{prev[1]:02d}" if prev[0] in _YEARS else "",
        "next": f"{after[0]}-{after[1]:02d}" if open_after else "",
    }


def tax_free_data(year: int, month: int, *, limit: int | None = None) -> dict[str, Any]:
    """Owner only. One row per record; "net_total" is the sale's total after credits, so the
    commercialista sees a sale a credit has shrunk. With `limit` (the PDF), the first `limit`
    records and `capped` when there are more."""
    found = ps.tax_free_month(year, month, limit=None if limit is None else limit + 1)
    capped = limit is not None and len(found) > limit
    return {
        "shop_name": shop_selectors.get_settings().shop_name,
        "month": f"{year}-{month:02d}",
        "month_label": _month_label(year, month),
        "capped": capped,
        "shown": limit if capped else len(found),
        "rows": [
            {
                "sale_date": r.sale_date,
                "number": r.number,
                "total": r.total,
                "net_total": r.net_total,
                "operator": r.operator,
                "form_number": r.form_number,
                "state_label": texts.tax_free_label(r.state),
                "validated_at": r.validated_at,
                "recorded_at": r.recorded_at,
            }
            for r in (found[:limit] if capped else found)
        ],
    }


def tax_free_sheet(d: dict[str, Any]) -> Sheet:
    table = Table(
        cols=[
            Col(_("Date"), "date", 12),
            Col(_("Order"), width=18),
            Col(_("Total"), "money", 14),
            Col(_("Total after credits"), "money", 20),
            Col(_("Operator"), width=20),
            Col(_("Form number"), width=20),
            Col(_("State"), width=14),
            Col(_("Validated on"), "date", 14),
            Col(_("Recorded on"), "date", 14),
        ],
        rows=[
            [
                r["sale_date"],
                r["number"],
                r["total"],
                r["net_total"],
                r["operator"],
                r["form_number"],
                r["state_label"],
                r["validated_at"],
                r["recorded_at"],
            ]
            for r in d["rows"]
        ],
    )
    return Sheet(f"Tax Free {d['month']}", [table])
