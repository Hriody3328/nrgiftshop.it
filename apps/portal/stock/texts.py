"""Words for the stock screens: translate the plain-English messages of `apps.stock` services,
movement-kind labels, and the human lines of the purchase history (never a name or an email)."""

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
    MovementKind.RETURN_VOID: gettext_lazy("Return voided (back in stock)"),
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


_FIELD_LABELS = {
    "supplier_id": gettext_lazy("supplier"),
    "date": gettext_lazy("date"),
    "invoice_ref": gettext_lazy("invoice no."),
    "note": gettext_lazy("note"),
    "bill_total": gettext_lazy("bill total"),
}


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


def history_lines(action: str, data: dict[str, Any] | None) -> list[str]:
    """Human lines for one log row of a purchase (owner pages only)."""
    data = data or {}
    if action == "stock.purchase_created":
        lines = [gettext("Created with %(n)d lines") % {"n": len(data.get("lines", []))}]
        paid = data.get("payment")
        if paid:
            lines.append(_paid_line(paid))
        return lines
    if action == "stock.purchase_voided":
        lines = [
            gettext("Voided: %(n)d lines, %(q)d pcs")
            % {"n": data.get("lines", 0), "q": data.get("qty", 0)}
        ]
        if data.get("payments"):
            lines.append(
                gettext("Payments voided: %(n)d (%(amount)s)")
                % {"n": data["payments"], "amount": money(data.get("paid"))}
            )
        return lines
    if action == "stock.purchase_confirmed":
        return [gettext("Confirmed: it can no longer be edited")]
    if action == "stock.purchase_payment_added":
        return [_paid_line(data)]
    if action == "stock.purchase_payment_voided":
        return [gettext("Payment voided: %(amount)s") % {"amount": money(data.get("amount"))}]
    if action == "stock.purchase_updated":
        lines: list[str] = []
        names = [str(_FIELD_LABELS.get(f, f)) for f in data.get("changes", {})]
        names += [str(_FIELD_LABELS.get(f, f)) for f in data.get("text_fields", [])]
        if names:
            lines.append(gettext("Changed: %(fields)s") % {"fields": ", ".join(names)})
        detail = data.get("lines", {})
        for key, text in (
            ("added", gettext("Lines added: %(n)d")),
            ("removed", gettext("Lines removed: %(n)d")),
            ("changed", gettext("Lines changed: %(n)d")),
        ):
            if detail.get(key):
                lines.append(text % {"n": len(detail[key])})
        return lines or [gettext("Changed")]
    return [action]


def return_history_lines(action: str, data: dict[str, Any] | None) -> list[str]:
    """Human lines for one log row of a purchase return (owner pages only)."""
    data = data or {}
    if action == "stock.return_created":
        return [
            ngettext(
                "Created: %(n)d line, %(q)d pcs",
                "Created: %(n)d lines, %(q)d pcs",
                len(data.get("lines", [])),
            )
            % {"n": len(data.get("lines", [])), "q": data.get("qty", 0)},
            gettext("Credit %(amount)s") % {"amount": money(data.get("credit_total"))},
        ]
    if action == "stock.return_voided":
        lines = [
            gettext("Voided: %(q)d pcs back in stock") % {"q": data.get("qty", 0)},
        ]
        if data.get("purchase_ids"):
            n = len(data["purchase_ids"])
            lines.append(
                ngettext(
                    "Credit taken back from %(n)d purchase",
                    "Credit taken back from %(n)d purchases",
                    n,
                )
                % {"n": n}
            )
        return lines
    return [action]
