"""Forms of the purchase-return screens (plan-021). They check shape only; `apps.stock.returns`
owns the rules (lots, limits, stale rates, the credit total)."""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django import forms
from django.http import QueryDict
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.portal.catalogue.forms.products import MoneyField
from apps.stock.models import MAX_QTY

from . import texts
from .forms import MAX_POSTED_LINES, _decimals, int_or_none

_QTY = re.compile(r"^[0-9]{1,5}$")


class ReturnHeaderForm(forms.Form):
    """Supplier, date, the supplier's credit note number, note and the typed credit total. The
    supplier is chosen from a plain select (required); the keys are hidden."""

    entry_key = forms.UUIDField(widget=forms.HiddenInput)
    supplier = forms.CharField(label=gettext_lazy("Supplier"), required=False)
    date = forms.DateField(
        label=gettext_lazy("Date"),
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date", "autocomplete": "off"}, format="%Y-%m-%d"),
    )
    credit_ref = forms.CharField(
        label=gettext_lazy("Credit note no."),
        max_length=60,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "enterkeyhint": "next"}),
    )
    note = forms.CharField(
        label=gettext_lazy("Note"),
        max_length=500,
        required=False,
        help_text=gettext_lazy("Do not type amounts or prices here."),
        widget=forms.Textarea(attrs={"rows": 3, "autocomplete": "off"}),
    )
    credit_total = MoneyField(
        label=gettext_lazy("Credit total"),
        required=False,
        help_text=gettext_lazy("Only when the supplier's credit note differs from the products."),
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # the page script (stock.js) finds the field by this marker and shows the sum as hint
        self.fields["credit_total"].widget.attrs.update({"data-credit-total": ""})

    def clean_supplier(self) -> int:
        value = int_or_none((self.cleaned_data.get("supplier") or "").strip())
        if value is None:
            raise forms.ValidationError(_("Choose a supplier."))
        return value

    def clean_credit_ref(self) -> str:
        return " ".join(self.cleaned_data.get("credit_ref", "").split())


class ReturnVoidForm(forms.Form):
    reason = forms.CharField(
        label=gettext_lazy("Reason"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 3, "autocomplete": "off"}),
    )


# ---- return lines -------------------------------------------------------------------------------


@dataclass
class ReturnRow:
    """One posted line: the lot, the quantity and the rate the page showed. `errors` maps a field
    (lot, qty, rate_seen) to messages."""

    lot_id: int | None
    qty: str
    rate_seen: str
    errors: dict[str, list[str]] = field(default_factory=dict)
    qty_value: int | None = None
    rate_value: Decimal | None = None

    def add_error(self, name: str, message: str) -> None:
        self.errors.setdefault(name, []).append(message)

    def parse(self) -> None:
        if self.lot_id is None:
            self.add_error("lot", _("Choose stock to return."))
        if _QTY.match(self.qty) and 1 <= int(self.qty) <= MAX_QTY:
            self.qty_value = int(self.qty)
        else:
            self.add_error("qty", _("Enter a quantity from 1 to 99,999."))
        try:
            value = MoneyField(required=True).clean(self.rate_seen)
        except forms.ValidationError:
            value = None
        if value is None or _decimals(self.rate_seen) > 2:
            self.add_error("rate_seen", _("The rates changed. Open the list again."))
        else:
            self.rate_value = value


def read_return_rows(post: QueryDict) -> tuple[list[ReturnRow], bool]:
    """The posted `lot[]`, `qty[]` and `rate_seen[]` lists as parsed rows. The flag is False when
    the lists differ in length or a lot id is malformed (a crafted or stale post: 422). Lines that
    can be paired are kept (the page shows them again); the rest are dropped."""
    lots, qtys, rates = post.getlist("lot[]"), post.getlist("qty[]"), post.getlist("rate_seen[]")
    if max(len(lots), len(qtys), len(rates)) > MAX_POSTED_LINES:
        return [], False
    complete = len({len(lots), len(qtys), len(rates)}) == 1
    rows: list[ReturnRow] = []
    for raw_lot, qty, rate in zip(lots, qtys, rates, strict=False):
        lot_id = int_or_none(raw_lot)
        if lot_id is None:
            complete = False
        row = ReturnRow(lot_id=lot_id, qty=qty.strip(), rate_seen=rate.strip())
        row.parse()
        rows.append(row)
    return rows, complete


def apply_return_errors(
    rows: list[ReturnRow], errors: dict[str, list[str]]
) -> dict[str, list[str]]:
    """Put `lines.<i>.<field>` service errors on their row; return the rest (translated)."""
    rest: dict[str, list[str]] = {}
    for key, messages_ in errors.items():
        parts = key.split(".")
        translated = [texts.translate(m) for m in messages_]
        if len(parts) == 3 and parts[0] == "lines" and parts[1].isdigit():
            index = int(parts[1])
            if index < len(rows):
                for message in translated:
                    rows[index].add_error(parts[2], message)
                continue
        rest.setdefault(key, []).extend(translated)
    return rest
