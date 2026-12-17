"""Forms of the stock screens. They check shape only; `apps.stock` services own the rules
(bounds, windows, stale stamps, the last say on every value)."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django import forms
from django.http import QueryDict
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.portal.catalogue.forms.products import MoneyField
from apps.stock.models import MAX_QTY

from . import texts

_DIGITS = re.compile(r"^[0-9]{1,12}$")
_QTY = re.compile(r"^[0-9]{1,5}$")
_MARKS = re.compile(r"[.,]")
_AFTER_LAST_MARK = re.compile(r"[.,](\d*)$")
MAX_POSTED_LINES = 250  # more than any live purchase plus its removed lines: a crafted post


def clean_q(raw: str | None, limit: int = 100) -> str:
    """A search box value: trimmed, one line, at most `limit` characters, no NUL (PostgreSQL
    refuses it in a query)."""
    return " ".join((raw or "").replace("\x00", " ").split())[:limit]


def int_or_none(raw: str | None) -> int | None:
    text = (raw or "").strip()
    return int(text) if _DIGITS.match(text) else None


class StampedForm(forms.Form):
    """Carries `loaded_at`, the stamp the service compares under a lock (ISO, full precision)."""

    loaded_at = forms.CharField(widget=forms.HiddenInput, required=False)

    def clean_loaded_at(self) -> datetime:
        raw = self.cleaned_data.get("loaded_at", "")
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            value = None  # type: ignore[assignment]
        if value is None or value.tzinfo is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value


class PurchaseHeaderForm(StampedForm):
    """Supplier, date, invoice, note and the hidden keys of the purchase form."""

    entry_key = forms.UUIDField(widget=forms.HiddenInput, required=False)
    rates_include_vat = forms.ChoiceField(
        choices=[("1", "1"), ("0", "0")], widget=forms.HiddenInput, required=False
    )
    supplier = forms.CharField(
        label=gettext_lazy("Supplier"), required=False, widget=forms.HiddenInput
    )
    date = forms.DateField(
        label=gettext_lazy("Date"),
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date", "autocomplete": "off"}, format="%Y-%m-%d"),
    )
    invoice_ref = forms.CharField(
        label=gettext_lazy("Invoice no."),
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

    def __init__(self, *args: Any, edit: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.edit = edit
        if edit:
            self.fields["loaded_at"].required = True
        else:
            self.fields["entry_key"].required = True
            self.fields["rates_include_vat"].required = True
            del self.fields["loaded_at"]

    def clean_supplier(self) -> int | None:
        raw = (self.cleaned_data.get("supplier") or "").strip()
        if not raw:
            return None
        value = int_or_none(raw)
        if value is None:
            raise forms.ValidationError(_("Choose an active supplier or leave it empty."))
        return value

    def clean_invoice_ref(self) -> str:
        return " ".join(self.cleaned_data.get("invoice_ref", "").split())


class VoidForm(StampedForm):
    reason = forms.CharField(
        label=gettext_lazy("Reason"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 3, "autocomplete": "off"}),
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["loaded_at"].required = True


class SupplierForm(StampedForm):
    name = forms.CharField(label=gettext_lazy("Name"), max_length=120)
    phone = forms.CharField(
        label=gettext_lazy("Phone"),
        max_length=20,
        required=False,
        widget=forms.TextInput(
            attrs={"type": "tel", "inputmode": "tel", "autocomplete": "off", "enterkeyhint": "next"}
        ),
    )
    email = forms.CharField(
        label=gettext_lazy("Email"),
        max_length=254,
        required=False,
        widget=forms.EmailInput(
            attrs={"autocomplete": "off", "autocapitalize": "off", "spellcheck": "false"}
        ),
    )
    vat_no = forms.CharField(
        label=gettext_lazy("VAT no."),
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "characters"}),
    )
    notes = forms.CharField(
        label=gettext_lazy("Notes"),
        max_length=500,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "autocomplete": "off"}),
    )

    def __init__(self, *args: Any, edit: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.edit = edit
        if edit:
            self.fields["loaded_at"].required = True
        else:
            del self.fields["loaded_at"]

    def service_kwargs(self) -> dict[str, str]:
        data = self.cleaned_data
        return {k: data.get(k, "") for k in ("name", "phone", "email", "vat_no", "notes")}


class QuickSupplierForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Supplier name"), max_length=120)


# ---- purchase lines -----------------------------------------------------------------------------


def _decimals(text: str) -> int:
    """How many digits the typed amount has after its decimal mark. One mark (or both marks): the
    last one is the decimal mark; a mark repeated alone (`1,240,500`) groups thousands."""
    cleaned = text.strip().replace("€", "").replace(" ", "").replace("\u00a0", "")
    marks = _MARKS.findall(cleaned)
    if not marks or (len(marks) > 1 and len(set(marks)) == 1):
        return 0
    match = _AFTER_LAST_MARK.search(cleaned)
    return len(match.group(1)) if match else 0


@dataclass
class LineRow:
    """One posted line. `errors` maps a field (qty, unit_cost, variant) to messages."""

    line_id: int | None
    variant_id: int | None
    qty: str
    unit_cost: str
    remove: bool = False
    errors: dict[str, list[str]] = field(default_factory=dict)
    qty_value: int | None = None
    cost_value: Decimal | None = None

    def add_error(self, name: str, message: str) -> None:
        self.errors.setdefault(name, []).append(message)

    def parse(self) -> None:
        """Fill `qty_value` / `cost_value` or the field errors. A line marked for removal needs
        neither."""
        if self.remove:
            self.qty_value = int(self.qty) if _QTY.match(self.qty) else 1
            self.cost_value = Decimal(0)
            return
        if self.variant_id is None:
            self.add_error("variant", _("Choose a product."))
        if _QTY.match(self.qty) and 1 <= int(self.qty) <= MAX_QTY:
            self.qty_value = int(self.qty)
        else:
            self.add_error("qty", _("Enter a quantity from 1 to 99,999."))
        if not self.unit_cost.strip():
            self.add_error("unit_cost", _("Enter the rate."))
            return
        try:
            self.cost_value = MoneyField(required=True).clean(self.unit_cost)
        except forms.ValidationError as exc:
            for message in exc.messages:
                self.add_error("unit_cost", message)
            return
        if _decimals(self.unit_cost) > 2:  # a rate is refused, never rounded silently
            self.cost_value = None
            self.add_error("unit_cost", _("Use at most 2 decimals."))


def read_lines(post: QueryDict, *, edit: bool) -> tuple[list[LineRow], bool]:
    """The posted line lists as rows, parsed. The flag is False when the lists have different
    lengths or an id is malformed (a crafted or stale post: answer 422 "form incomplete")."""
    variants = post.getlist("variant[]")
    qtys = post.getlist("qty[]")
    costs = post.getlist("unit_cost[]")
    ids = post.getlist("line_id[]") if edit else [""] * len(variants)
    removes = post.getlist("remove[]") if edit else ["0"] * len(variants)
    sizes = {len(variants), len(qtys), len(costs), len(ids), len(removes)}
    if len(sizes) != 1 or len(variants) > MAX_POSTED_LINES:
        return [], False
    rows: list[LineRow] = []
    complete = True
    for raw_line, raw_variant, qty, cost, raw_remove in zip(
        ids, variants, qtys, costs, removes, strict=True
    ):
        line_id = int_or_none(raw_line)
        if raw_line.strip() and line_id is None:
            complete = False
        row = LineRow(
            line_id=line_id,
            variant_id=int_or_none(raw_variant),
            qty=qty.strip(),
            unit_cost=cost.strip(),
            remove=raw_remove == "1" and line_id is not None,
        )
        row.parse()
        rows.append(row)
    return rows, complete


def apply_service_errors(rows: list[LineRow], errors: dict[str, list[str]]) -> dict[str, list[str]]:
    """Put `lines.<i>.<field>` errors on their line; return the rest (translated)."""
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


def today() -> date:
    from django.utils import timezone

    return timezone.localdate()
