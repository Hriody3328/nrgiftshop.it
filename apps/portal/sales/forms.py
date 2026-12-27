"""Forms and small shared helpers of the sales pages (plan-008 A4): deliveries, record payment and
counter sale. Forms check shape only; the orders services own every rule."""

from collections.abc import Callable
from functools import wraps
from typing import Any

from django import forms
from django.http import HttpRequest, HttpResponse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache

from apps.accounts.models import Role, User
from apps.orders.models import MAX_LINE_UNITS
from apps.orders.pricing import QuoteItem
from apps.orders.services.ledger import StaffMethod

MAX_TICKET_LINES = 40  # more distinct items than any shop sale; keeps a forged POST small
MAX_BULK_ORDERS = 100
PAYPAL_QR = "paypal"  # the counter sale's fourth way to pay (plan-024)


def private_page(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Customer data on the page: `no-store` (S09). A page with a POST form also sends
    `Referrer-Policy: same-origin`, never `no-referrer` (browsers then post `Origin: null` and
    Django's CSRF check answers 403)."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        response = never_cache(view)(request, *args, **kwargs)
        response["Referrer-Policy"] = "same-origin"
        return response

    return wrapper


class MethodChoices(forms.Form):
    """Cash, card terminal or bank transfer. PayPal is not a choice here (S06)."""

    method = forms.ChoiceField(
        choices=[(m.value, m.value) for m in StaffMethod], label=_("Payment method")
    )
    reference = forms.CharField(max_length=100, required=False, label=_("Reference"))


class CounterSaleForm(MethodChoices):
    sale_key = forms.UUIDField()
    expected_total = forms.DecimalField(max_digits=12, decimal_places=2)
    coupon_code = forms.CharField(max_length=40, required=False)  # the code the screen priced
    other_customer = forms.BooleanField(required=False)  # plan-024 3.4: a PayPal sale is waiting

    def __init__(self, *args: Any, paypal: bool = False, **kwargs: Any) -> None:
        """`paypal`: PayPal QR is ready, so it is a choice (the counter sale only, never the
        shared `MethodChoices`)."""
        super().__init__(*args, **kwargs)
        if paypal:
            field: forms.ChoiceField = self.fields["method"]  # type: ignore[assignment]
            field.choices = [*field.choices, (PAYPAL_QR, PAYPAL_QR)]


class ContactFields(forms.Form):
    """The optional quick contact of a counter sale. Shape only (length, a stray NUL); the
    service trims, validates the email and decides whether a linked account overrides it."""

    contact_name = forms.CharField(max_length=150, required=False, strip=True)
    contact_phone = forms.CharField(max_length=30, required=False, strip=True)
    contact_email = forms.CharField(max_length=254, required=False, strip=True)


def posted_coupon(data: Any) -> str:
    """The code to price: the box the person just typed in (`coupon`), else the one the ticket
    carries (`coupon_code`, what the last quote used). Stripped, upper-case (K1) and cut to 40."""
    raw = data["coupon"] if "coupon" in data else data.get("coupon_code", "")
    return " ".join(str(raw).replace("\x00", " ").split()).upper()[:40]


class CustomerPick(forms.Form):
    """The owner's optional customer link: a live customer account (the service re-checks)."""

    customer = forms.ModelChoiceField(
        queryset=User.objects.filter(role=Role.CUSTOMER, is_active=True, erased_at__isnull=True),
        required=False,
    )


def posted_lines(data: Any) -> tuple[list[QuoteItem], bool]:
    """The ticket from `variant[]` / `qty[]`: duplicates merged, quantities clamped to 1..999.
    The second value is False when something was malformed (not a number, too many lines)."""
    variants = data.getlist("variant[]")
    quantities = data.getlist("qty[]")
    merged: dict[int, int] = {}
    ok = len(variants) == len(quantities) and len(variants) <= MAX_TICKET_LINES
    for raw_variant, raw_qty in zip(variants[:MAX_TICKET_LINES], quantities, strict=False):
        try:
            variant_id, qty = int(raw_variant), int(raw_qty)
        except ValueError:
            ok = False
            continue
        if variant_id < 1:
            ok = False
            continue
        merged[variant_id] = min(MAX_LINE_UNITS, merged.get(variant_id, 0) + max(1, qty))
    return [QuoteItem(v, q) for v, q in merged.items()], ok
