"""Checkout forms: they check the SHAPE of what the browser posted (D0008). Rules and prices live in
the orders services; a price or total posted by a browser is not a field here and is ignored."""

import re
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

DELIVERIES = ("standard", "express", "pickup")
OPTIONS = ("A", "B", "C")
ORDER_NUMBER = re.compile(r"^NR-\d{4}-\d{6,}$")


class CheckoutForm(forms.Form):
    email = forms.EmailField(max_length=254, label=_("Email"))
    name = forms.CharField(max_length=150, label=_("Name"))
    phone = forms.CharField(max_length=30, required=False, label=_("Phone"))
    delivery_method = forms.ChoiceField(
        choices=[(d, d) for d in DELIVERIES], label=_("Delivery"), initial="standard"
    )
    recipient = forms.CharField(max_length=150, required=False, label=_("Recipient"))
    street = forms.CharField(max_length=150, required=False, label=_("Street and number"))
    cap = forms.CharField(max_length=5, required=False, label=_("Postcode"))
    city = forms.CharField(max_length=80, required=False, label=_("City"))
    province = forms.CharField(max_length=2, required=False, label=_("Province"))
    address_phone = forms.CharField(max_length=30, required=False, label=_("Phone"))
    notes = forms.CharField(max_length=300, required=False, label=_("Notes"))
    payment_option = forms.ChoiceField(choices=[(o, o) for o in OPTIONS], initial="A")
    accept_terms = forms.BooleanField(
        required=True, error_messages={"required": _("You must accept the terms to order.")}
    )
    checkout_key = forms.CharField(max_length=64, required=False)
    quote_fingerprint = forms.CharField(max_length=4000, required=False)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("delivery_method") == "pickup":
            return data
        if not data.get("street"):
            self.add_error("street", _("Enter the street and number."))
        cap = data.get("cap", "")
        if not (cap.isdigit() and len(cap) == 5):
            self.add_error("cap", _("Enter a five-digit postcode."))
        if not data.get("city"):
            self.add_error("city", _("Enter the city."))
        province = data.get("province", "")
        if len(province) != 2 or not province.isalpha():
            self.add_error("province", _("Enter the province (two letters)."))
        if not data.get("recipient") and data.get("name"):
            data["recipient"] = data["name"]
        return data


class QuoteForm(forms.Form):
    """Lenient: a bad value falls back to the default, the page is just re-priced."""

    delivery_method = forms.CharField(required=False)
    cap = forms.CharField(max_length=20, required=False)
    payment_option = forms.CharField(required=False)

    def values(self) -> tuple[str, str, str]:
        """(delivery, cap, option), defaults for anything missing or invalid."""
        return quote_values(self.data)


def quote_values(data: Any) -> tuple[str, str, str]:
    raw_delivery = data.get("delivery_method", "")
    delivery = raw_delivery if raw_delivery in DELIVERIES else "standard"
    cap = (data.get("cap", "") or "").strip()
    cap = cap if cap.isdigit() and len(cap) == 5 and delivery != "pickup" else ""
    raw_option = data.get("payment_option", "")
    option = raw_option if raw_option in OPTIONS else "A"
    return delivery, cap, option


class ResendLinkForm(forms.Form):
    number = forms.CharField(max_length=40, label=_("Order number"))
    email = forms.EmailField(max_length=254, label=_("Email"))

    def clean_number(self) -> str:
        return self.cleaned_data["number"].strip().upper()
