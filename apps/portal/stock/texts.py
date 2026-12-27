"""Words for the stock screens: translate the plain-English messages of `apps.stock` services,
movement-kind labels, and the human lines of the purchase history (never a name or an email)."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from django.utils.translation import gettext, gettext_lazy, gettext_noop, ngettext

from apps.core.templatetags.shop_format import money
from apps.stock.models import MovementKind, SupplierPayMethod

# Msgids emitted by the stock services (listed so makemessages / the .po script find them).
STATIC = (
    gettext_noop("%(n)d are already used: the quantity cannot be lower."),
    gettext_noop("%(n)d units are reserved by open orders."),
    gettext_noop("A deactivated supplier has this name."),
    gettext_noop("A deactivated supplier is for the owner only."),
    gettext_noop("A line's product cannot be changed."),
    gettext_noop("A person must void a purchase."),
    gettext_noop("A staff or owner actor is required."),
    gettext_noop("A supplier with this name already exists."),
    gettext_noop("%(what)s is for the owner only."),
    gettext_noop("Add from 1 to %(n)d products."),
    gettext_noop("Enter a quantity from %(min)d to %(max)d."),
    gettext_noop("Enter a valid amount with at most 2 decimals."),
    gettext_noop("This amount is out of range."),
    gettext_noop("Use at most %(n)d characters on one line."),
    gettext_noop("Choose an active supplier or leave it empty."),
    gettext_noop("No lines left: use Void instead."),
    gettext_noop("Nothing changed."),
    gettext_noop("Already saved."),
    gettext_noop("Some of this stock was already used."),
    gettext_noop("Stock from a line was already used: it stays."),
    gettext_noop("The 24-hour edit window has closed."),
    gettext_noop("The IVA setting changed. Check the rates."),
    gettext_noop("The date cannot be in the future."),
    gettext_noop("The date cannot change: some stock was already used."),
    gettext_noop("The date is too far in the past (365 days at most)."),
    gettext_noop("The form is incomplete. Reload the page and try again."),
    gettext_noop("This entry was already used."),
    gettext_noop("This field is required."),
    gettext_noop("This product is already in the list."),
    gettext_noop("This purchase has too many lines. Start a new purchase."),
    gettext_noop("This purchase was changed by someone else."),
    gettext_noop("This purchase was voided."),
    gettext_noop("This supplier was changed by someone else."),
    gettext_noop("Too many products in this purchase."),
    gettext_noop("Use at most 500 characters."),
    gettext_noop("Use at most 60 characters on one line."),
    gettext_noop("Write a reason of 3 to 300 characters."),
    # plan-018: supplier payments
    gettext_noop("A person must record a payment."),
    gettext_noop("A person must void a payment."),
    gettext_noop("Choose a payment type."),
    gettext_noop("Enter an amount above zero."),
    gettext_noop("Nothing is due on this purchase."),
    gettext_noop("Set the bill total first: the rates of this purchase exclude IVA."),
    gettext_noop("This is more than the amount to pay."),
    gettext_noop("This is more than what is due."),
    gettext_noop("This purchase has too many payments."),
    gettext_noop("Type the bill total: the rates of this purchase exclude IVA."),
    gettext_noop("Use at most 80 characters on one line."),
    gettext_noop("You can only change your own purchases."),
    gettext_noop("Write a note of 3 to 300 characters."),
    gettext_noop("Enter the unit cost."),
    gettext_noop("The counted quantity equals the stock."),
    gettext_noop("Choose what to do."),
    gettext_noop("Choose a reason."),
    gettext_noop("Choose a supplier."),
    gettext_noop("The stock changed since you opened this."),
    gettext_noop("The damaged stock changed since you opened this."),
    gettext_noop("More units than are left in this damaged lot."),
    gettext_noop("The price changed since you opened this."),
    gettext_noop("The old price is in the way: edit it on the product page."),
    gettext_noop("Not enough free stock."),
    gettext_noop("Not enough stock in the lots."),
    gettext_noop("Enter a valid quantity."),
    gettext_noop("The price must be greater than zero."),
    gettext_noop("Invalid price."),
    gettext_noop("An active variant needs a price."),
    gettext_noop("Enter a valid amount."),
    gettext_noop("Write decimals with a point, like 1240.00."),
    gettext_noop("This amount is too large."),
    # plan-020: supplier payments over several purchases
    gettext_noop("The amounts changed since you opened this."),
    gettext_noop("Too many purchases in one payment."),
    gettext_noop("A purchase is listed twice."),
    gettext_noop("The amount is less than what is placed on purchases."),
    gettext_noop("Choose purchases of this supplier."),
    gettext_noop("This is part of a supplier payment: void that payment."),
    gettext_noop("This purchase has too many payments to lower its total."),
    gettext_noop(
        "The supplier cannot be changed while this purchase has payments. "
        "Void its payments first, or add a new purchase."
    ),
    # plan-021: purchase returns and supplier refunds
    gettext_noop("A purchase return"),
    gettext_noop("Recording a supplier refund"),
    gettext_noop("Voiding a supplier refund"),
    gettext_noop("Paying a supplier"),
    gettext_noop("Voiding a supplier payment"),
    gettext_noop("Choose stock of this supplier."),
    gettext_noop("Type the credit total: the rates of this purchase exclude IVA."),
    gettext_noop("Void the refund first."),
    gettext_noop("Return voided"),
    gettext_noop("Supplier payment voided"),
    gettext_noop("This stock is already in the list."),
    gettext_noop("The rates changed. Open the list again."),
    gettext_noop("Only %(n)d left in this lot."),
    gettext_noop("The date cannot be before the purchase."),
    gettext_noop("This is more than the supplier's credit."),
    gettext_noop("This credit comes from a return: void the return."),
    gettext_noop(
        "The supplier cannot be changed: goods of this purchase were returned to the supplier."
    ),
)


def translate(message: str) -> str:
    """Translated text of a stock-service message (unknown text is returned unchanged). A `Msg`
    gets its values after the lookup, so the translated sentence can hold them."""
    text = gettext(str(message))
    params = getattr(message, "params", None)
    return text % params if params else text


KIND_LABELS = {
    MovementKind.PURCHASE_IN: gettext_lazy("Purchase"),
    MovementKind.PURCHASE_FIX: gettext_lazy("Purchase correction"),
    MovementKind.ADJUST_IN: gettext_lazy("Adjustment (in)"),
    MovementKind.ADJUST_OUT: gettext_lazy("Adjustment (out)"),
    MovementKind.DAMAGED_IN: gettext_lazy("Marked damaged"),
    MovementKind.WRITE_OFF: gettext_lazy("Written off"),
    MovementKind.REPAIR_IN: gettext_lazy("Repaired"),
    MovementKind.SUPPLIER_RETURN: gettext_lazy("Returned to supplier"),
    MovementKind.SALE_OUT: gettext_lazy("Sale"),
    MovementKind.RETURN_VOID: gettext_lazy("Return voided (back in stock)"),
    MovementKind.CUSTOMER_RETURN: gettext_lazy("Customer return"),
    MovementKind.RETURN_DAMAGED: gettext_lazy("Customer return, damaged"),
}


REASON_LABELS = {
    "count": gettext_lazy("Count"),
    "add": gettext_lazy("Added"),
    "gift": gettext_lazy("Gift"),
    "sample": gettext_lazy("Sample"),
    "lost": gettext_lazy("Lost"),
    "other": gettext_lazy("Other"),
    "supplier": gettext_lazy("Returned to supplier"),
}


def reason_label(reason: str) -> str:
    label = REASON_LABELS.get(reason)
    return str(label) if label else ""


def kind_label(kind: str) -> str:
    label = KIND_LABELS.get(MovementKind(kind)) if kind in MovementKind.values else None
    return str(label) if label else kind


def method_label(method: str | None) -> str:
    """The words for a supplier payment type ("" for an unknown one)."""
    try:
        return str(SupplierPayMethod(method).label)
    except ValueError:
        return ""


def _paid_line(data: dict[str, Any]) -> str:
    return gettext("Paid %(amount)s (%(method)s)") % {
        "amount": money(data.get("amount")),
        "method": method_label(data.get("method")),
    }


# ---- history: one log row -> the changes it holds, old -> new (owner pages only) ---------------
#
# Each item is a dict with the same keys, so a strict template never meets a missing one:
#   kind   "field" (a header field), "line" (a line's qty / rate), "add", "remove", "return"
#          (a line of a purchase return) or "plain" (a sentence)
#   what   what changed: a field name, or a product name with its options
#   sub    the SKU of a product ("" otherwise)
#   parts  [{label, old, new}]: the values that changed
#   text   one sentence ("4 pcs at 2,00 €", "changed", "Confirmed: …")
# Invoice no. and note are free text: the log keeps only that they changed (plan-004 S7).


@dataclass(frozen=True)
class HistoryNames:
    """The names behind the ids of the log rows: supplier names, purchase lines (variant, qty,
    rate) and (product name with options, SKU) per variant."""

    suppliers: dict[int, str] = field(default_factory=dict)
    lines: dict[int, dict[str, Any]] = field(default_factory=dict)
    variants: dict[int, tuple[str, str]] = field(default_factory=dict)


def _item(
    kind: str,
    *,
    what: str = "",
    sub: str = "",
    parts: list[dict[str, str]] | None = None,
    text: str = "",
) -> dict[str, Any]:
    return {"kind": kind, "what": what, "sub": sub, "parts": parts or [], "text": text}


def _part(label: str, old: str, new: str) -> dict[str, str]:
    return {"label": label, "old": old, "new": new}


def _plain(text: str) -> dict[str, Any]:
    return _item("plain", text=text)


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _supplier(value: Any, names: HistoryNames) -> str:
    key = _int(value)
    if key is None:
        return gettext("No supplier")
    return names.suppliers.get(key) or gettext("Supplier #%(id)d") % {"id": key}


def _day(value: Any) -> str:
    try:
        return date.fromisoformat(str(value)).strftime("%d/%m/%Y")
    except ValueError:
        return str(value)


def _amount(value: Any) -> str:
    return gettext("not set") if value is None else money(value)


def _product(variant_id: Any, names: HistoryNames) -> tuple[str, str]:
    key = _int(variant_id)
    found = names.variants.get(key) if key is not None else None
    return found or (gettext("A product"), "")


def _pcs(qty: Any, unit_cost: Any) -> str:
    n = _int(qty) or 0
    return ngettext("%(q)d pc at %(rate)s", "%(q)d pcs at %(rate)s", n) % {
        "q": n,
        "rate": money(unit_cost),
    }


_HEADER = (
    ("supplier_id", gettext_lazy("Supplier"), _supplier),
    ("date", gettext_lazy("Date"), lambda v, _n: _day(v)),
    ("bill_total", gettext_lazy("Bill total"), lambda v, _n: _amount(v)),
)
_TEXT_FIELDS = {"invoice_ref": gettext_lazy("Invoice no."), "note": gettext_lazy("Note")}


def _header_items(data: dict[str, Any], names: HistoryNames) -> list[dict[str, Any]]:
    changes = data.get("changes") if isinstance(data.get("changes"), dict) else {}
    items = []
    for key, label, show in _HEADER:
        pair = changes.get(key)
        if isinstance(pair, list) and len(pair) == 2:
            old, new = (show(v, names) for v in pair)
            items.append(_item("field", what=str(label), parts=[_part("", old, new)]))
    for key in data.get("text_fields") or []:
        label = _TEXT_FIELDS.get(key)
        if label:
            items.append(_item("field", what=str(label), text=gettext("changed")))
    return items


def _line_items(detail: Any, names: HistoryNames) -> list[dict[str, Any]]:
    if not isinstance(detail, dict):
        return []
    items = []
    changed = detail.get("changed") if isinstance(detail.get("changed"), dict) else {}
    for line_id, values in changed.items():
        line = names.lines.get(_int(line_id) or 0, {})
        what, sku = _product(line.get("variant_id"), names)
        parts = []
        qty = values.get("qty") if isinstance(values, dict) else None
        if isinstance(qty, list) and len(qty) == 2:
            parts.append(_part(gettext("Qty"), str(qty[0]), str(qty[1])))
        cost = values.get("unit_cost") if isinstance(values, dict) else None
        if isinstance(cost, list) and len(cost) == 2:
            parts.append(_part(gettext("Rate"), money(cost[0]), money(cost[1])))
        items.append(_item("line", what=what, sub=sku, parts=parts))
    for added in detail.get("added") or []:
        if isinstance(added, dict):
            what, sku = _product(added.get("variant_id"), names)
            text = _pcs(added.get("qty"), added.get("unit_cost"))
            items.append(_item("add", what=what, sub=sku, text=text))
    for line_id in detail.get("removed") or []:
        line = names.lines.get(_int(line_id) or 0)
        what, sku = _product(line and line.get("variant_id"), names)
        text = _pcs(line["qty"], line["unit_cost"]) if line else ""
        items.append(_item("remove", what=what, sub=sku, text=text))
    return items


def _credit_item(credit: Any) -> list[dict[str, Any]]:
    if not isinstance(credit, dict):
        return []
    try:
        total = Decimal(str(credit.get("trimmed") or 0)) + Decimal(
            str(credit.get("converted") or 0)
        )
    except ArithmeticError:
        return []
    if total <= 0:
        return []
    return [
        _plain(
            gettext("%(amount)s paid above the new total moved to supplier credit")
            % {"amount": money(total)}
        )
    ]


def history_items(action: str, data: Any, names: HistoryNames) -> list[dict[str, Any]]:
    """The changes one log row of a purchase holds (owner pages only)."""
    data = data if isinstance(data, dict) else {}
    if action == "stock.purchase_created":
        n = len(data.get("lines", []))
        items = [
            _plain(ngettext("Created with %(n)d line", "Created with %(n)d lines", n) % {"n": n})
        ]
        paid = data.get("payment")
        if paid:
            items.append(_plain(_paid_line(paid)))
        return items
    if action == "stock.purchase_voided":
        n = _int(data.get("lines")) or 0
        items = [
            _plain(
                ngettext("Voided: %(n)d line, %(q)d pcs", "Voided: %(n)d lines, %(q)d pcs", n)
                % {"n": n, "q": data.get("qty", 0)}
            )
        ]
        if data.get("payments"):
            items.append(
                _plain(
                    gettext("Payments voided: %(n)d (%(amount)s)")
                    % {"n": data["payments"], "amount": money(data.get("paid"))}
                )
            )
        return items
    if action == "stock.purchase_confirmed":
        return [_plain(gettext("Confirmed: it can no longer be edited"))]
    if action == "stock.purchase_payment_added":
        return [_plain(_paid_line(data))]
    if action == "stock.purchase_payment_voided":
        return [
            _plain(gettext("Payment voided: %(amount)s") % {"amount": money(data.get("amount"))})
        ]
    if action == "stock.purchase_updated":
        items = _header_items(data, names) + _line_items(data.get("lines"), names)
        items += _credit_item(data.get("credit"))
        return items or [_plain(gettext("Changed"))]
    return [_plain(action)]


def return_history_items(action: str, data: Any, names: HistoryNames) -> list[dict[str, Any]]:
    """What one log row of a purchase return holds (owner pages only)."""
    data = data if isinstance(data, dict) else {}
    if action == "stock.return_created":
        lines = [ln for ln in data.get("lines") or [] if isinstance(ln, dict)]
        items = [
            _plain(
                ngettext(
                    "Created: %(n)d line, %(q)d pcs",
                    "Created: %(n)d lines, %(q)d pcs",
                    len(lines),
                )
                % {"n": len(lines), "q": data.get("qty", 0)}
            )
        ]
        for line in lines:
            what, sku = _product(line.get("variant_id"), names)
            text = _pcs(line.get("qty"), line.get("unit_cost"))
            items.append(_item("return", what=what, sub=sku, text=text))
        items.append(
            _plain(gettext("Credit %(amount)s") % {"amount": money(data.get("credit_total"))})
        )
        return items
    if action == "stock.return_voided":
        items = [_plain(gettext("Voided: %(q)d pcs back in stock") % {"q": data.get("qty", 0)})]
        if data.get("purchase_ids"):
            n = len(data["purchase_ids"])
            items.append(
                _plain(
                    ngettext(
                        "Credit taken back from %(n)d purchase",
                        "Credit taken back from %(n)d purchases",
                        n,
                    )
                    % {"n": n}
                )
            )
        return items
    return [_plain(action)]
