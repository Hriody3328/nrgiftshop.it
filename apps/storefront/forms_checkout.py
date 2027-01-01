"""Checkout forms: they check the SHAPE of what the browser posted (D0008). Rules and prices live in
the orders services; a price or total posted by a browser is not a field here and is ignored."""

import re
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.accounts.selectors import addresses_of
from apps.core.validators import normalize_cap, normalize_province

DELIVERIES = ("standard", "express", "pickup")
OPTIONS = ("A", "B", "C")
MIN_PHONE_DIGITS = 8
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
    # The legal text codes the page showed (shape only; the view compares them with the live ones).
    terms_version = forms.CharField(max_length=20, required=False)
    privacy_version = forms.CharField(max_length=20, required=False)
    # Customers only (plan-007 S2): one of their saved addresses, and "keep this new address".
    saved_address = forms.ChoiceField(
        required=False,
        choices=[],
        error_messages={"invalid_choice": _("Enter the delivery address.")},
    )
    save_address = forms.BooleanField(required=False)

    def __init__(self, *args: Any, user: User | None = None, **kwargs: Any) -> None:
        """`user` is a logged-in customer: the email is the account email (never read from the
        post) and `saved_address` accepts only that user's address ids. Anyone else has no
        choices, so any posted id fails with the same error as a deleted one (no oracle)."""
        super().__init__(*args, **kwargs)
        self.user = user
        saved = addresses_of(user.pk) if user is not None else []
        ids = [str(a.pk) for a in saved]
        self.address_ids = ids
        self.address_phones = {str(a.pk): a.phone for a in saved}
        self.fields["saved_address"].choices = [("", "")] + [(i, i) for i in ids]  # type: ignore[attr-defined]
        if user is not None:
            self.fields["email"] = forms.CharField(required=False)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if self.user is not None:
            data["email"] = self.user.email
        if data.get("delivery_method") == "pickup":
            return data
        # the courier (or our own driver) calls before the delivery (BRD 01 section 6)
        self._check_phone(data, "phone")
        if data.get("saved_address"):
            # the saved address is used as stored: the manual fields are ignored
            for name in (
                "recipient",
                "street",
                "cap",
                "city",
                "province",
                "address_phone",
                "notes",
            ):
                data[name] = ""
            data["save_address"] = False
            self._need_phone(data, self.address_phones.get(data["saved_address"], ""))
            return data
        self._check_phone(data, "address_phone")
        self._need_phone(data, data.get("address_phone", ""))
        if not data.get("street"):
            self.add_error("street", _("Enter the street and number."))
        try:
            data["cap"] = normalize_cap(data.get("cap", ""))
        except ValidationError:
            self.add_error("cap", _("Enter a five-digit postcode."))
        if not data.get("city"):
            self.add_error("city", _("Enter the city."))
        try:
            data["province"] = normalize_province(data.get("province", ""))
        except ValidationError:
            self.add_error("province", _("Enter the province (two letters)."))
        if not data.get("recipient") and data.get("name"):
            data["recipient"] = data["name"]
        return data

    def _check_phone(self, data: dict[str, Any], name: str) -> None:
        digits = [ch for ch in data.get(name, "") if ch.isdigit()]
        if data.get(name) and len(digits) < MIN_PHONE_DIGITS:
            self.add_error(name, _("Enter a valid phone number."))

    def _need_phone(self, data: dict[str, Any], recipient_phone: str) -> None:
        if "phone" in self.errors or "address_phone" in self.errors:
            return
        if not data.get("phone") and not recipient_phone:
            self.add_error("phone", _("Enter a phone number for the delivery."))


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
