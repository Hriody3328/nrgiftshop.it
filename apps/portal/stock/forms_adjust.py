"""Forms of the owner screens in Build B: adjustments, damaged stock and the one-tap price.

They check shape only (digits, the choice lists, a note of 3 to 300 characters). `apps.stock`
services own the rules (bounds, stale stamps, the reserved units) and have the last say.
"""

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.portal.catalogue.forms.products import MoneyField

from .forms import _decimals, int_or_none

_QTY = re.compile(r"^[0-9]{1,5}$")
_REQUIRED = gettext_lazy("This field is required.")

MODE_CHOICES = [
    ("count", gettext_lazy("Count")),
    ("add", gettext_lazy("Add")),
    ("remove", gettext_lazy("Remove")),
    ("supplier", gettext_lazy("Return to supplier")),
]
REASON_CHOICES = [
    ("gift", gettext_lazy("Gift")),
    ("sample", gettext_lazy("Sample")),
    ("lost", gettext_lazy("Lost")),
    ("other", gettext_lazy("Other")),
]


class EuroField(MoneyField):
    """MoneyField that refuses a third decimal instead of rounding it (S6)."""

    def to_python(self, value: Any) -> Any:
        amount = super().to_python(value)
        if amount is not None and _decimals(str(value)) > 2:
            raise forms.ValidationError(_("Use at most 2 decimals."))
        return amount

    def widget_attrs(self, widget: forms.Widget) -> dict[str, str]:
        return {**super().widget_attrs(widget), "enterkeyhint": "next"}


def _note_field() -> forms.CharField:
    return forms.CharField(
        label=gettext_lazy("Note"),
        max_length=300,
        help_text=gettext_lazy("Always required: say why. Do not type amounts here."),
        widget=forms.Textarea(attrs={"rows": 3, "autocomplete": "off"}),
    )


def _qty_field(label: Any, *, required: bool = False) -> forms.CharField:
    return forms.CharField(
        label=label,
        required=required,
        max_length=5,
        widget=forms.TextInput(
            attrs={
                "inputmode": "numeric",
                "pattern": "[0-9]*",
                "autocomplete": "off",
                "enterkeyhint": "next",
                "maxlength": "5",
            }
        ),
    )


class _OwnerForm(forms.Form):
    """Shared parsing helpers."""

    def _parse(self, name: str, minimum: int) -> int | None:
        raw = (self.cleaned_data.get(name) or "").strip()
        if _QTY.match(raw) and minimum <= int(raw) <= 99999:
            return int(raw)
        return None

    def _int(self, name: str, *, minimum: int) -> int | None:
        """The parsed number, or None after putting an error on the field."""
        if not (self.cleaned_data.get(name) or "").strip():
            self.add_error(name, str(_REQUIRED))
            return None
        value = self._parse(name, minimum)
        if value is None:
            self.add_error(
                name,
                _("Enter a quantity from %(min)d to %(max)d.") % {"min": minimum, "max": 99999},
            )
        return value

    def clean_note(self) -> str:
        text = " ".join((self.cleaned_data.get("note") or "").split())
        if not 3 <= len(text) <= 300:
            raise forms.ValidationError(_("Write a note of 3 to 300 characters."))
        return text

    def _supplier(self) -> int | None:
        value = int_or_none(self.cleaned_data.get("supplier"))
        if value is None:
            self.add_error("supplier", _("Choose a supplier."))
        return value


class AdjustForm(_OwnerForm):
    """One form for the four adjustment modes; `service_kwargs()` holds what the mode needs."""

    variant = forms.CharField(widget=forms.HiddenInput)
    expected_on_hand = forms.CharField(widget=forms.HiddenInput)
    batch = forms.UUIDField(widget=forms.HiddenInput, required=False)  # one-time id per render
    mode = forms.ChoiceField(
        label=gettext_lazy("What do you want to do?"),
        choices=MODE_CHOICES,
        widget=forms.RadioSelect,
    )
    counted = _qty_field(gettext_lazy("Counted quantity"))
    qty = _qty_field(gettext_lazy("Quantity"))
    reason = forms.ChoiceField(
        label=gettext_lazy("Reason"),
        choices=[("", "—"), *REASON_CHOICES],
        required=False,
    )
    unit_cost = EuroField(label=gettext_lazy("Unit cost (€)"), required=False)
    supplier = forms.CharField(label=gettext_lazy("Supplier"), required=False)
    credit_amount = EuroField(label=gettext_lazy("Credit (€)"), required=False)
    note = _note_field()

    def clean_variant(self) -> int:
        value = int_or_none(self.cleaned_data.get("variant"))
        if value is None:
            raise forms.ValidationError(_("Choose a product."))
        return value

    def clean_expected_on_hand(self) -> int:
        value = int_or_none(self.cleaned_data.get("expected_on_hand"))
        if value is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        mode = data.get("mode")
        self.kwargs: dict[str, Any] = {}
        if mode == "count":
            self.kwargs["counted"] = self._int("counted", minimum=0)
            self.kwargs["unit_cost"] = data.get("unit_cost")
        elif mode == "add":
            self.kwargs["qty"] = self._int("qty", minimum=1)
            if data.get("unit_cost") is None:
                self.add_error("unit_cost", str(_REQUIRED))
            self.kwargs["unit_cost"] = data.get("unit_cost")
        elif mode == "remove":
            self.kwargs["qty"] = self._int("qty", minimum=1)
            if not data.get("reason"):
                self.add_error("reason", _("Choose a reason."))
            self.kwargs["reason"] = data.get("reason", "")
        elif mode == "supplier":
            self.kwargs["qty"] = self._int("qty", minimum=1)
            self.kwargs["supplier_id"] = self._supplier()
            self.kwargs["credit_amount"] = data.get("credit_amount")
        return data

    def service_kwargs(self) -> dict[str, Any]:
        data = self.cleaned_data
        return {
            "variant_id": data["variant"],
            "mode": data["mode"],
            "expected_on_hand": data["expected_on_hand"],
            "note": data["note"],
            "batch": data.get("batch"),
            **self.kwargs,
        }


class MarkDamagedForm(_OwnerForm):
    variant = forms.CharField(widget=forms.HiddenInput)
    expected_on_hand = forms.CharField(widget=forms.HiddenInput)
    batch = forms.UUIDField(widget=forms.HiddenInput, required=False)  # one-time id per render
    qty = _qty_field(gettext_lazy("Damaged units"), required=True)
    note = _note_field()

    def clean_variant(self) -> int:
        value = int_or_none(self.cleaned_data.get("variant"))
        if value is None:
            raise forms.ValidationError(_("Choose a product."))
        return value

    def clean_expected_on_hand(self) -> int:
        value = int_or_none(self.cleaned_data.get("expected_on_hand"))
        if value is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value

    def clean_qty(self) -> int:
        value = self._parse("qty", 1)
        if value is None:
            raise forms.ValidationError(_("Enter a quantity from 1 to 99,999."))
        return value


class DamagedActionForm(_OwnerForm):
    """Write off, repair or send to the supplier: qty, stale stamp, note (+ supplier, credit)."""

    qty = _qty_field(gettext_lazy("Units"), required=True)
    expected_qty_left = forms.CharField(widget=forms.HiddenInput)
    note = _note_field()
    supplier = forms.CharField(label=gettext_lazy("Supplier"), required=False)
    credit_amount = EuroField(label=gettext_lazy("Credit (€)"), required=False)

    def __init__(self, *args: Any, with_supplier: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.with_supplier = with_supplier
        if not with_supplier:
            del self.fields["supplier"]
            del self.fields["credit_amount"]

    def clean_expected_qty_left(self) -> int:
        value = int_or_none(self.cleaned_data.get("expected_qty_left"))
        if value is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value

    def clean_qty(self) -> int:
        value = self._parse("qty", 1)
        if value is None:
            raise forms.ValidationError(_("Enter a quantity from 1 to 99,999."))
        return value

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        self.supplier_id: int | None = None
        if self.with_supplier:
            self.supplier_id = self._supplier()
        return data


class PriceForm(forms.Form):
    """The rate panel's Apply: the new price and the price the panel showed (stale guard)."""

    price = EuroField(label=gettext_lazy("New price (€)"), required=True)
    expected_price = forms.CharField(required=False, widget=forms.HiddenInput)

    def clean_price(self) -> Decimal:
        value = self.cleaned_data.get("price")
        if value is None:
            raise forms.ValidationError(str(_REQUIRED))
        return value  # type: ignore[no-any-return]

    def clean_expected_price(self) -> Decimal | None:
        raw = (self.cleaned_data.get("expected_price") or "").strip()
        if not raw:
            return None
        try:
            value = Decimal(raw)
        except InvalidOperation as exc:
            raise forms.ValidationError(_("Reload the page and try again.")) from exc
        if not value.is_finite():
            raise forms.ValidationError(_("Reload the page and try again."))
        return value
