"""The 80 mm till ticket of an order (owner 2026-12-29): the receipt's facts, short, for a small
POS printer on the shop PC or on a phone over Bluetooth. Printed in Italian or English, the one the
cashier picked. Its words are written here in both languages (a printed paper for the customer,
not portal UI). Reads only."""

import math
from typing import Any

from django.urls import reverse
from django.utils import translation

from apps.marketing import selectors as marketing_selectors
from apps.orders import customer_selectors
from apps.orders.models import Order

from . import present

LANGS = (("it", "IT", "Italiano"), ("en", "EN", "English"))
DEFAULT_LANG = "it"

TEXTS: dict[str, dict[str, str]] = {
    "it": {
        "title": "Ricevuta",
        "non_fiscal": "Documento non fiscale",
        "order": "Ordine",
        "vat": "P.IVA",
        "customer": "Cliente",
        "subtotal": "Subtotale",
        "coupon": "Sconto",
        "free_shipping": "Spedizione gratuita",
        "shipping": "Spedizione",
        "credits": "Crediti",
        "total": "TOTALE",
        "paid": "Pagato",
        "balance": "Da pagare",
        "refund": "Rimborso",
        "items": "Articoli",
        "thanks": "Grazie e arrivederci!",
    },
    "en": {
        "title": "Receipt",
        "non_fiscal": "Not a fiscal receipt",
        "order": "Order",
        "vat": "VAT",
        "customer": "Customer",
        "subtotal": "Subtotal",
        "coupon": "Discount",
        "free_shipping": "Free shipping",
        "shipping": "Shipping",
        "credits": "Credits",
        "total": "TOTAL",
        "paid": "Paid",
        "balance": "Still to pay",
        "refund": "Refund",
        "items": "Items",
        "thanks": "Thank you, see you soon!",
    },
}

METHODS: dict[str, dict[str, str]] = {
    "it": {
        "cash": "Contanti",
        "card_terminal": "Carta (POS)",
        "bank_transfer": "Bonifico",
        "paypal": "PayPal",
    },
    "en": {
        "cash": "Cash",
        "card_terminal": "Card",
        "bank_transfer": "Bank transfer",
        "paypal": "PayPal",
    },
}


def ticket_report(number: str, lang: str = DEFAULT_LANG) -> dict[str, str]:
    """The ticket as a report link for the report modal (`portal/reports/_modal_link.html`), in
    `lang`. `base` lets portal/js/print.js put the cashier's chosen language in. No Excel file."""
    base = reverse("portal:order_ticket", kwargs={"number": number})
    q = f"?lang={ticket_lang(lang)}"
    return {
        "kind": "Ticket",
        "ref": number,
        "base": base,
        "url": base + q,
        "doc_url": f"{base}doc/{q}",
        "pdf_url": f"{base}pdf/{q}",
        "xlsx_url": "",
    }


# The PDF's page is as long as the ticket (a roll has no pages): WeasyPrint cannot size a page to
# its content, so the length is counted from what is printed, in mm, a little generously.
_ROW_MM = 4.6  # one 12 px line at 1.35
_CHARS_PER_ROW = 34


def _rows(text: str) -> int:
    return max(1, math.ceil(len(text) / _CHARS_PER_ROW))


def pdf_height_mm(data: dict[str, Any]) -> int:
    shop = data["shop"]
    shown = ("legal_name", "street", "city", "phone", "vat_number")
    shop_rows = sum(1 for key in shown if shop[key])
    mm = 8 + 16 + 7 + shop_rows * _ROW_MM  # padding, logo, shop name
    mm += 4 * 5.5 + 7  # the dashed rules, the title
    mm += (3 if data["name"] else 2) * _ROW_MM
    for line in data["lines"]:
        mm += (_rows(f"{line['name']} {line['variant']}") + 1) * _ROW_MM + 1.5
    sums = 2 + bool(data["coupon_discount"] or data["coupon_code"])
    sums += bool(data["shipping_fee"]) + bool(data["credits"]) + bool(data["balance"])
    mm += sums * _ROW_MM + 8 + len(data["payments"]) * _ROW_MM  # 8: the total
    mm += 2 * _ROW_MM + 6  # thanks, the note, some paper to tear
    return math.ceil(mm)


def ticket_lang(value: str | None) -> str:
    """`it` or `en`; anything else is the default (Italian)."""
    return value if value in TEXTS else DEFAULT_LANG


def ticket_data(number: str, *, lang: str, owner: bool) -> dict[str, Any] | None:
    """The ticket of a delivered order, its item names in `lang`. None when there is no such
    order or its goods were never given (a PayPal sale still waiting). A personal coupon code is
    masked for everyone but the owner, as on the receipt."""
    order = Order.objects.filter(number=number).first()
    if order is None or present.never_delivered(order):
        return None
    lang = ticket_lang(lang)
    with translation.override(lang):  # receipt_view picks the item names by the language
        data = customer_selectors.receipt_view(order)
    data["coupon_code"] = marketing_selectors.order_code_for_viewer(
        data["coupon_code"], owner=owner
    )
    methods = METHODS[lang]
    data["payments"] = [
        {**row, "method_label": methods.get(row["method"], row["method"])}
        for row in data["payments"]
    ]
    data["units"] = sum(line["qty"] for line in data["lines"])
    data["t"] = TEXTS[lang]
    data["lang"] = lang
    return data
