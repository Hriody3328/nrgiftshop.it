"""Forms of the customer account pages (plan-007 S1).

Forms check shape and give translated messages; `customer_services` re-checks every value and
owns the rules (D0008). The same core validators run in both places."""

from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.accounts.customer_services import AddressData
from apps.accounts.models import Language
from apps.core.validators import clean_line, normalize_cap, normalize_mobile, normalize_province

REASON_MAX = 300
_MESSAGES = {
    "cap": _("Enter a 5-digit CAP."),
    "province": _("Enter the 2-letter province."),
    "mobile": _("Enter a valid mobile number."),
    "control": _("Control characters are not allowed."),
}


def _run(fn: Any, value: str, *args: Any) -> str:
    """Run a core validator and re-raise it with a translated message."""
    try:
        return str(fn(value, *args))
    except ValidationError as exc:
        raise ValidationError(
            _MESSAGES.get(exc.code or "", exc.messages[0]), code=exc.code
        ) from None


def _text(attrs: dict[str, str], *, max_length: int, required: bool = True) -> forms.CharField:
    return forms.CharField(
        max_length=max_length,
        required=required,
        widget=forms.TextInput(attrs=attrs),
    )


class AddressForm(forms.Form):
    """One saved address. Used alone (add / edit) and with a prefix inside the profile form."""

    label = _text({"autocomplete": "off"}, max_length=40, required=False)
    recipient_name = _text({"autocomplete": "shipping name"}, max_length=150)
    street = _text({"autocomplete": "shipping street-address"}, max_length=150)
    cap = _text({"autocomplete": "shipping postal-code", "inputmode": "numeric"}, max_length=5)
    city = _text({"autocomplete": "shipping address-level2"}, max_length=80)
    province = _text(
        {"autocomplete": "shipping address-level1", "autocapitalize": "characters"}, max_length=2
    )
    phone = _text(
        {"autocomplete": "shipping tel", "inputmode": "tel"}, max_length=30, required=False
    )
    notes = forms.CharField(
        max_length=300, required=False, widget=forms.Textarea(attrs={"rows": 3})
    )
    make_default = forms.BooleanField(required=False)

    def _line(self, name: str, max_len: int) -> str:
        text = _run(clean_line, self.cleaned_data.get(name, ""), max_len)
        if self.fields[name].required and not text:
            raise ValidationError(self.fields[name].error_messages["required"], code="required")
        return text

    def clean_label(self) -> str:
        return self._line("label", 40)

    def clean_recipient_name(self) -> str:
        return self._line("recipient_name", 150)

    def clean_street(self) -> str:
        return self._line("street", 150)

    def clean_city(self) -> str:
        return self._line("city", 80)

    def clean_phone(self) -> str:
        return self._line("phone", 30)

    def clean_notes(self) -> str:
        return self._line("notes", 300)

    def clean_cap(self) -> str:
        return _run(normalize_cap, self.cleaned_data["cap"])

    def clean_province(self) -> str:
        return _run(normalize_province, self.cleaned_data["province"])

    def to_data(self) -> AddressData:
        d = self.cleaned_data
        return AddressData(
            recipient_name=d["recipient_name"],
            street=d["street"],
            cap=d["cap"],
            city=d["city"],
            province=d["province"],
            label=d["label"],
            phone=d["phone"],
            notes=d["notes"],
        )

    @classmethod
    def from_address(cls, address: Any) -> "AddressForm":
        return cls(
            initial={
                "label": address.label,
                "recipient_name": address.recipient_name,
                "street": address.street,
                "cap": address.cap,
                "city": address.city,
                "province": address.province,
                "phone": address.phone,
                "notes": address.notes,
                "make_default": address.is_default,
            }
        )


class ProfileForm(forms.Form):
    full_name = _text({"autocomplete": "name"}, max_length=150)
    phone = _text(
        {"autocomplete": "tel", "inputmode": "tel", "placeholder": "+39 3xx xxx xxxx"},
        max_length=30,
    )

    def clean_full_name(self) -> str:
        name = _run(clean_line, self.cleaned_data["full_name"], 150)
        if not name:
            raise ValidationError(
                self.fields["full_name"].error_messages["required"], code="required"
            )
        return name

    def clean_phone(self) -> str:
        return _run(normalize_mobile, self.cleaned_data["phone"])


class CancelRequestForm(forms.Form):
    reason = forms.CharField(max_length=REASON_MAX, required=False)

    def clean_reason(self) -> str:
        return _run(clean_line, self.cleaned_data["reason"], REASON_MAX)


class LanguageForm(forms.Form):
    language = forms.ChoiceField(choices=Language.choices)


class NewsletterForm(forms.Form):
    on = forms.BooleanField(required=False)


class DeleteForm(forms.Form):
    understand = forms.BooleanField(required=True)
