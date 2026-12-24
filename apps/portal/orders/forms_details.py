"""The "Edit details" form of an online order (plan-022 WP5). It only parses and bounds the text;
which fields may change, the address and CAP rules and the stale check are in
`apps.orders.services.details`."""

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.orders.models import DETAIL_FIELDS

# model field -> (label, max length, autocomplete hint, input mode)
_TEXT: dict[str, tuple[Any, int, str, str]] = {
    "name": (_("Name"), 150, "off", "text"),
    "phone": (_("Phone"), 30, "off", "tel"),
    "addr_recipient": (_("Recipient"), 150, "off", "text"),
    "addr_street": (_("Street"), 150, "off", "text"),
    "addr_cap": (_("CAP"), 5, "off", "numeric"),
    "addr_city": (_("City"), 80, "off", "text"),
    "addr_province": (_("Province"), 2, "off", "text"),
    "addr_phone": (_("Delivery phone"), 30, "off", "tel"),
    "addr_notes": (_("Delivery note"), 300, "off", "text"),
}
CONTACT_GROUP = ("name", "phone")
ADDRESS_GROUP = (
    "addr_recipient",
    "addr_street",
    "addr_cap",
    "addr_city",
    "addr_province",
    "addr_phone",
    "addr_notes",
)


class DetailsForm(forms.Form):
    """Only the fields in `allowed` exist on the form, so a forged extra POST key is ignored by
    the form and refused by the service. `details_version` is the stale stamp."""

    details_version = forms.IntegerField(widget=forms.HiddenInput, min_value=0)

    def __init__(self, *args: Any, allowed: frozenset[str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for field in DETAIL_FIELDS:
            if field not in allowed:
                continue
            label, limit, autocomplete, mode = _TEXT[field]
            self.fields[field] = forms.CharField(
                label=label,
                max_length=limit,
                required=field == "name",
                strip=True,
                widget=forms.TextInput(
                    attrs={"autocomplete": autocomplete, "inputmode": mode, "maxlength": limit}
                ),
            )

    def groups(self) -> dict[str, list[Any]]:
        """The bound fields by card: contact and address."""
        return {
            "contact": [self[f] for f in CONTACT_GROUP if f in self.fields],
            "address": [self[f] for f in ADDRESS_GROUP if f in self.fields],
        }

    def values(self) -> dict[str, str]:
        """The cleaned texts of the editable fields (after `is_valid()`)."""
        return {f: self.cleaned_data[f] for f in DETAIL_FIELDS if f in self.fields}
