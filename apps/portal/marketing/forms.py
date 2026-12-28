"""Shape checks for the Coupons screens. Every business rule (code format, ranges, scope, locks,
stale guard) stays in `apps.marketing.services.coupons`; a service refusal is put back on the form
with `put_errors` so the owner sees it next to the field."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

from django import forms
from django.http import QueryDict
from django.utils.translation import gettext_lazy as _

from apps.catalogue.models import Product
from apps.marketing.models import CouponKind
from apps.marketing.selectors import STATUSES, Choice
from apps.marketing.services.coupons import CouponInput
from apps.portal.catalogue.forms.products import MoneyField
from apps.portal.stock.forms import clean_q

from .texts import translate

MAX_IDS = 200  # a crafted post stays small
DT_FORMATS = ["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"]
DT_WIDGET = "%Y-%m-%dT%H:%M"
ID_FIELDS = ("include_categories", "include_products", "exclude_categories", "exclude_products")


@dataclass(frozen=True)
class ListQuery:
    """The list's GET parameters, cleaned: an unknown status is "all", a junk page is page 1."""

    q: str = ""
    status: str = ""
    page: str = ""

    @classmethod
    def from_get(cls, get: QueryDict) -> "ListQuery":
        status = get.get("status", "")
        return cls(
            q=clean_q(get.get("q")),
            status=status if status in STATUSES else "",
            page=get.get("page", ""),
        )

    @property
    def has_filters(self) -> bool:
        return bool(self.q or self.status)

    def url(self, base: str, **extra: str | None) -> str:
        """`base?...` with the query; `extra` overrides `status` / `page` (None or "" drops it).
        A bare `base?` is kept when nothing is set (the phone scroll window appends `&page=N`)."""
        values = {"q": self.q, "status": self.status, "page": ""}
        for key, value in extra.items():
            values[key] = value or ""
        return f"{base}?{urlencode([(k, v) for k, v in values.items() if v])}"


class IdList(forms.TypedMultipleChoiceField):
    """Posted ids (checkboxes). The services check that they exist; here only digits and a cap."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(coerce=int, required=False, choices=(), **kwargs)

    def valid_value(self, value: str) -> bool:
        return str(value).isdigit() and len(str(value)) <= 12

    def clean(self, value: Any) -> Any:
        if isinstance(value, list | tuple) and len(value) > MAX_IDS:
            raise forms.ValidationError(_("Too many items chosen."))
        return super().clean(value)


class CouponForm(forms.Form):
    """The owner's New / Edit form. Text fields are lenient here: the service refuses bad values
    with a message per field."""

    code = forms.CharField(
        required=False,
        max_length=60,
        label=_("Code"),
        widget=forms.TextInput(
            attrs={"autocapitalize": "characters", "autocomplete": "off", "spellcheck": "false"}
        ),
    )
    name = forms.CharField(
        required=False,
        max_length=200,
        label=_("Internal name"),
        help_text=_("Only you see this."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    text_it = forms.CharField(
        required=False,
        max_length=400,
        label=_("Text for customers (Italian)"),
        help_text=_("Shown under the discount line. Empty: a standard text."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    text_en = forms.CharField(
        required=False,
        max_length=400,
        label=_("Text for customers (English)"),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    status = forms.CharField(required=False, max_length=20)
    kind = forms.CharField(required=False, max_length=20)
    value = MoneyField(required=False, label=_("Value"))
    max_discount = MoneyField(
        required=False,
        label=_("Highest discount (€)"),
        help_text=_("Optional cap for a percentage."),
    )
    starts_at = forms.DateTimeField(
        required=False,
        input_formats=DT_FORMATS,
        label=_("Starts"),
        help_text=_("Empty: now (Italian time)."),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_WIDGET),
    )
    ends_at = forms.DateTimeField(
        required=False,
        input_formats=DT_FORMATS,
        label=_("Ends"),
        help_text=_("Empty: no end."),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DT_WIDGET),
    )
    min_subtotal = MoneyField(
        required=False,
        label=_("Minimum order (€)"),
        help_text=_("Compared with the cart after offer prices."),
    )
    applies_to = forms.CharField(required=False, max_length=20)
    include_categories = IdList()
    include_products = IdList()
    exclude_categories = IdList()
    exclude_products = IdList()
    max_uses = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=2**31 - 1,
        label=_("Total uses"),
        help_text=_("Empty: no limit."),
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "min": "1"}),
    )
    max_uses_per_customer = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=2**31 - 1,
        label=_("Uses per customer"),
        help_text=_("Empty: no limit."),
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "min": "1"}),
    )
    personal = forms.BooleanField(required=False, label=_("Personal coupon"))
    recipients = forms.CharField(
        required=False,
        max_length=6000,
        label=_("Recipients (one email per line)"),
        help_text=_("Only these customers can use the code. At most 50."),
        widget=forms.Textarea(attrs={"rows": 4, "autocomplete": "off", "spellcheck": "false"}),
    )
    loaded_at = forms.CharField(required=False, max_length=64, widget=forms.HiddenInput)
    issued = forms.CharField(required=False, max_length=400, widget=forms.HiddenInput)

    def __init__(self, *args: Any, locked: tuple[str, ...] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in locked:  # K26: shown but not editable (a browser then does not post them)
            if name in self.fields:
                self.fields[name].widget.attrs["disabled"] = True

    def clean_recipients(self) -> str:
        return self.cleaned_data["recipients"].replace("\x00", "")

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        needs_value = data.get("kind") != CouponKind.FREE_SHIPPING and data.get("value") is None
        if needs_value and "value" not in self.errors:
            self.add_error("value", _("This field is required."))
        return data

    def ids(self, name: str) -> set[int]:
        """The ids chosen in a checkbox group, also when the form is invalid."""
        raw = self[name].value() or []
        return {int(i) for i in raw if str(i).isdigit()}

    def to_input(self) -> CouponInput:
        """Valid form to the service input. `starts_at` None means "now" on create, "keep" on
        edit; a blank per-customer limit means unlimited."""
        cd = self.cleaned_data
        return CouponInput(
            code=cd["code"],
            name=cd["name"],
            kind=cd["kind"],
            value=cd["value"] if cd["value"] is not None else Decimal("0"),
            text_it=cd["text_it"],
            text_en=cd["text_en"],
            status=cd["status"],
            max_discount=cd["max_discount"],
            starts_at=cd["starts_at"],
            ends_at=cd["ends_at"],
            min_subtotal=cd["min_subtotal"],
            applies_to=cd["applies_to"],
            include_categories=tuple(cd["include_categories"]),
            include_products=tuple(cd["include_products"]),
            exclude_categories=tuple(cd["exclude_categories"]),
            exclude_products=tuple(cd["exclude_products"]),
            max_uses=cd["max_uses"],
            max_uses_per_customer=cd["max_uses_per_customer"],
            personal=cd["personal"],
            recipients=tuple(ln.strip() for ln in cd["recipients"].splitlines() if ln.strip()),
        )

    def loaded_at_value(self) -> datetime | None:
        """The `loaded_at` stamp the page carried (None when missing or not an ISO time)."""
        try:
            stamp = datetime.fromisoformat(self.cleaned_data.get("loaded_at", ""))
        except ValueError:
            return None
        return stamp if stamp.tzinfo is not None else None

    def put_errors(self, errors: dict[str, list[str]]) -> None:
        """Show the service's messages on their fields (an unknown field goes on top)."""
        for name, messages_ in errors.items():
            target = name if name in self.fields else None
            for message in messages_:
                self.add_error(target, translate(message))


class SorryForm(forms.Form):
    """The sorry-coupon form (D8): type, value, days valid, and the signed issue time."""

    kind = forms.CharField(required=False, max_length=20)
    value = MoneyField(required=False, label=_("Value"))
    valid_days = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=365,
        label=_("Valid for (days)"),
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "min": "1", "max": "365"}),
    )
    issued = forms.CharField(required=False, max_length=400)


class ConfirmForm(forms.Form):
    """Resume's confirm page: only the signed issue time."""

    issued = forms.CharField(required=False, max_length=400)


def product_labels(ids: set[int] | list[int]) -> list[Choice]:
    """Names of the chosen products for the chips (one query): English, else Italian (D0012)."""
    if not ids:
        return []
    rows = Product.objects.filter(pk__in=list(ids)).order_by("name_it", "id")
    return [
        Choice(p["id"], p["name_en"] or p["name_it"])
        for p in rows.values("id", "name_it", "name_en")
    ]
