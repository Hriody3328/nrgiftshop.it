"""Forms of the settings screens. They check shape and parse input; `apps.shop` services own
the rules (bounds, CAP lists, stale stamps, the last say on every value)."""

import re
from datetime import datetime
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.portal.catalogue.forms.products import MoneyField
from apps.shop import selectors
from apps.shop.models import (
    AB_EXPIRY_MINUTES,
    C_EXPIRY_HOURS,
    MAX_LINE_QTY,
    MAX_OPEN_UNPAID,
    MAX_ORDER_UNITS,
    RETURN_WINDOW_DAYS,
    CapKind,
    Carrier,
    ShippingCode,
    ShippingMethod,
    ShopSettings,
)

METHOD_TITLES = {
    ShippingCode.STANDARD: _("Standard delivery"),
    ShippingCode.EXPRESS: _("Express delivery"),
    ShippingCode.PICKUP: _("Pickup in the shop"),
}
_PERCENT = re.compile(r"^[0-9]{1,3}$")
CAP_HELP = _("One per line or comma-separated.")


class PercentField(forms.Field):
    """A whole number from 0 to 100; `30` and `30%` both work."""

    widget = forms.TextInput

    def widget_attrs(self, widget: forms.Widget) -> dict[str, str]:
        attrs = super().widget_attrs(widget)
        attrs.update({"inputmode": "numeric", "autocomplete": "off", "maxlength": "4"})
        return attrs

    def to_python(self, value: Any) -> int | None:
        text = str(value).strip() if value not in self.empty_values else ""
        text = text.removesuffix("%").strip()
        if not text:
            return None
        if not _PERCENT.match(text) or int(text) > 100:
            raise forms.ValidationError(_("Enter a whole number from 0 to 100."))
        return int(text)


def _caps_widget() -> forms.Textarea:
    """No `inputmode`: the iOS number pad has no separator key (A7)."""
    return forms.Textarea(
        attrs={"rows": 4, "autocapitalize": "off", "autocomplete": "off", "spellcheck": "false"}
    )


class StampedForm(forms.Form):
    """Carries the page stamp (`loaded_at`) the service compares under a lock."""

    stamp_field = ""
    loaded_at = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args: Any, row: ShopSettings, **kwargs: Any) -> None:
        self.row = row
        extra = kwargs.pop("initial", {})
        initial = {
            **self.initial_from(row),
            "loaded_at": getattr(row, self.stamp_field).isoformat(),
            **extra,
        }
        super().__init__(*args, initial=initial, **kwargs)

    def initial_from(self, row: ShopSettings) -> dict[str, Any]:
        return {}

    def clean_loaded_at(self) -> datetime:
        raw = self.cleaned_data.get("loaded_at", "")
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            value = None  # type: ignore[assignment]
        if value is None or value.tzinfo is None:
            raise forms.ValidationError(_("Reload the page and try again."))
        return value


class ShopInfoForm(StampedForm):
    stamp_field = "shop_info_updated_at"

    shop_name = forms.CharField(label=_("Shop name"), max_length=80)
    legal_name = forms.CharField(label=_("Legal name"), max_length=120, required=False)
    vat_number = forms.CharField(
        label=_("VAT number (P.IVA)"),
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "characters"}),
    )
    address_street = forms.CharField(
        label=_("Street and number"),
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "street-address"}),
    )
    address_cap = forms.CharField(
        label=_("CAP"),
        max_length=5,
        required=False,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "postal-code"}),
    )
    address_city = forms.CharField(label=_("City"), max_length=80, required=False)
    address_province = forms.CharField(
        label=_("Province"),
        max_length=2,
        required=False,
        widget=forms.TextInput(attrs={"autocapitalize": "characters", "autocomplete": "off"}),
    )
    phone = forms.CharField(
        label=_("Phone"),
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel", "autocomplete": "tel"}),
    )
    email = forms.CharField(
        label=_("Email"),
        max_length=254,
        required=False,
        widget=forms.EmailInput(attrs={"inputmode": "email", "autocapitalize": "off"}),
    )
    whatsapp = forms.CharField(
        label=_("WhatsApp number"),
        max_length=30,
        required=False,
        help_text=_("With the country code, for example +39 333 1234567."),
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel", "autocomplete": "off"}),
    )
    instagram_url = forms.CharField(
        label=_("Instagram link"),
        max_length=200,
        required=False,
        widget=forms.URLInput(
            attrs={"inputmode": "url", "autocomplete": "off", "autocapitalize": "off"}
        ),
    )
    facebook_url = forms.CharField(
        label=_("Facebook link"),
        max_length=200,
        required=False,
        widget=forms.URLInput(
            attrs={"inputmode": "url", "autocomplete": "off", "autocapitalize": "off"}
        ),
    )
    opening_hours_it = forms.CharField(
        label=_("Opening hours (Italian)"),
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    opening_hours_en = forms.CharField(
        label=_("Opening hours (English)"),
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    logo = forms.FileField(
        label=_("Logo"),
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/*"}),
    )
    clear_logo = forms.BooleanField(label=_("Remove the current logo"), required=False)

    FIELDS = [
        "shop_name",
        "legal_name",
        "vat_number",
        "address_street",
        "address_cap",
        "address_city",
        "address_province",
        "phone",
        "email",
        "whatsapp",
        "instagram_url",
        "facebook_url",
        "opening_hours_it",
        "opening_hours_en",
    ]

    def initial_from(self, row: ShopSettings) -> dict[str, Any]:
        return {name: getattr(row, name) for name in self.FIELDS}

    def service_kwargs(self) -> dict[str, Any]:
        data = self.cleaned_data
        return {
            **{name: data[name] for name in self.FIELDS},
            "logo": data.get("logo") or None,
            "clear_logo": bool(data.get("clear_logo")),
        }


def _limit_field(label: object, bounds: tuple[int, int], help_text: object = "") -> forms.Field:
    """A whole number with min / max (the service and the DB CHECK enforce the same bounds)."""
    return forms.IntegerField(
        label=label,
        min_value=bounds[0],
        max_value=bounds[1],
        help_text=help_text,
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )


class PaymentsForm(StampedForm):
    stamp_field = "payments_updated_at"

    manual_confirm_enabled = forms.BooleanField(
        label=_("Manual confirm (deposit / pay later)"),
        required=False,
        help_text=_("Off: an order is confirmed only when the full online payment arrives."),
    )
    option_b_enabled = forms.BooleanField(label=_("Deposit + cash on delivery"), required=False)
    option_c_enabled = forms.BooleanField(label=_("Pay later"), required=False)
    deposit_pct = PercentField(label=_("Deposit (%)"))
    deposit_min = MoneyField(label=_("Minimum deposit (€)"))
    deposit_full_below = MoneyField(
        label=_("Full payment when the total is up to (€)"),
        help_text=_("Orders up to this total are paid in full. 0 turns this off."),
    )
    pay_later_limit = MoneyField(label=_("Pay-later limit (€)"))
    cod_caps = forms.CharField(
        label=_("CAPs where cash on delivery works"),
        required=False,
        max_length=20000,
        widget=_caps_widget(),
        help_text=CAP_HELP,
    )
    purchase_rates_include_vat = forms.BooleanField(
        label=_("Purchase prices include IVA"), required=False
    )
    ab_expiry_minutes = _limit_field(
        _("Unpaid PayPal order expires after (minutes)"), AB_EXPIRY_MINUTES
    )
    c_expiry_hours = _limit_field(
        _("Pay-later order waits for confirmation (hours)"), C_EXPIRY_HOURS
    )
    max_open_unpaid = _limit_field(_("Open unpaid orders per customer"), MAX_OPEN_UNPAID)
    max_line_qty = _limit_field(_("Most units of one item per order"), MAX_LINE_QTY)
    max_order_units = _limit_field(_("Most units in one order"), MAX_ORDER_UNITS)
    refused_deposit_default = forms.ChoiceField(
        label=_("Deposit when a delivery is refused"),
        choices=[("keep", _("Keep the deposit")), ("refund", _("Refund the deposit"))],
    )

    return_window_days = forms.IntegerField(
        label=_("Return window (days)"),
        min_value=RETURN_WINDOW_DAYS[0],
        max_value=RETURN_WINDOW_DAYS[1],
        required=False,  # empty keeps the current value
        help_text=_(
            "Days after delivery in which a return can be asked. A change also counts for orders "
            "already delivered."
        ),
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    tax_free_min = MoneyField(
        label=_("Tax Free minimum sale (€)"),
        help_text=_("A Tax Free record needs a fully paid counter sale of at least this amount."),
    )
    tax_free_operators = forms.CharField(
        label=_("Tax Free operators"),
        required=False,
        max_length=1000,
        widget=forms.Textarea(
            attrs={"rows": 4, "autocapitalize": "off", "autocomplete": "off", "spellcheck": "false"}
        ),
        help_text=_('One per line, at most 10. "Other" is always offered on the sale.'),
    )

    FIELDS = [
        "manual_confirm_enabled",
        "option_b_enabled",
        "option_c_enabled",
        "deposit_pct",
        "deposit_min",
        "deposit_full_below",
        "pay_later_limit",
        "purchase_rates_include_vat",
        "ab_expiry_minutes",
        "c_expiry_hours",
        "max_open_unpaid",
        "max_line_qty",
        "max_order_units",
        "refused_deposit_default",
        "tax_free_min",
        "return_window_days",
    ]

    def __init__(self, *args: Any, row: ShopSettings, **kwargs: Any) -> None:
        super().__init__(*args, row=row, **kwargs)
        if not row.manual_confirm_enabled:
            # Saved off: B and C cannot be turned on until the switch is saved on (server-side
            # state, no inline script). A disabled field keeps its initial value (False).
            for name in ("option_b_enabled", "option_c_enabled"):
                self.fields[name].disabled = True
                self.fields[name].help_text = _("Turn on Manual confirm and save to use this.")

    def initial_from(self, row: ShopSettings) -> dict[str, Any]:
        return {
            **{name: getattr(row, name) for name in self.FIELDS},
            "cod_caps": "\n".join(selectors.cap_list(CapKind.COD)),
            "tax_free_operators": "\n".join(row.tax_free_operators),
        }

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if not data.get("manual_confirm_enabled"):
            data["option_b_enabled"] = False  # the DB CHECK allows no B / C while the switch is off
            data["option_c_enabled"] = False
        return data


class ShippingForm(StampedForm):
    stamp_field = "shipping_updated_at"

    free_shipping_threshold = MoneyField(
        label=_("Free shipping from (€)"),
        required=False,
        help_text=_("Leave empty to never offer free shipping."),
    )
    express_caps = forms.CharField(
        label=_("CAPs where Express is offered"),
        required=False,
        max_length=20000,
        widget=_caps_widget(),
        help_text=CAP_HELP,
    )

    def __init__(
        self, *args: Any, row: ShopSettings, methods: list[ShippingMethod], **kwargs: Any
    ) -> None:
        self.methods = methods
        super().__init__(*args, row=row, **kwargs)
        for m in methods:
            self._add_method_fields(m)

    def _add_method_fields(self, m: ShippingMethod) -> None:
        code = m.code
        self.fields[f"{code}-name_it"] = forms.CharField(label=_("Name (Italian)"), max_length=60)
        self.fields[f"{code}-name_en"] = forms.CharField(
            label=_("Name (English)"), max_length=60, required=False
        )
        self.fields[f"{code}-fee"] = MoneyField(label=_("Fee (€)"))
        self.fields[f"{code}-active"] = forms.BooleanField(
            label=_("Offer this method"), required=False
        )
        # Owner-only (this whole page is): what the shop pays the carrier.
        self.fields[f"{code}-cost_to_shop"] = MoneyField(label=_("Cost to the shop (€)"))
        self.fields[f"{code}-carrier"] = forms.ChoiceField(
            label=_("Carrier"),
            choices=[
                (Carrier.NONE, _("None")),
                (Carrier.SENDCLOUD, _("Sendcloud")),
                (Carrier.OWN_STAFF, _("Own staff")),
            ],
        )
        initial = {
            f"{code}-name_it": m.name_it,
            f"{code}-name_en": m.name_en,
            f"{code}-fee": m.fee,
            f"{code}-active": m.active,
            f"{code}-cost_to_shop": m.cost_to_shop,
            f"{code}-carrier": m.carrier,
        }
        if code == ShippingCode.EXPRESS:
            self.fields[f"{code}-cutoff_time"] = forms.TimeField(
                label=_("Order before (cut-off time)"),
                required=False,
                input_formats=["%H:%M", "%H:%M:%S"],
                widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
                help_text=_("Leave empty for no cut-off."),
            )
            initial[f"{code}-cutoff_time"] = m.cutoff_time
        for name, value in initial.items():
            self.initial.setdefault(name, value)

    def initial_from(self, row: ShopSettings) -> dict[str, Any]:
        return {
            "free_shipping_threshold": row.free_shipping_threshold,
            "express_caps": "\n".join(selectors.cap_list(CapKind.EXPRESS)),
        }

    def cards(self) -> list[dict[str, Any]]:
        """One entry per method with its bound fields: Standard, Pickup, then Express (owner
        2026-12-29: Pickup sits under Standard; the tall Express card takes the right column)."""
        out = []
        place = {ShippingCode.STANDARD: 0, ShippingCode.PICKUP: 1, ShippingCode.EXPRESS: 2}
        for m in sorted(self.methods, key=lambda m: place.get(m.code, 3)):
            names = [
                "name_it",
                "name_en",
                "fee",
                "cost_to_shop",
                "carrier",
                "cutoff_time",
                "active",
            ]
            fields = {n: self[f"{m.code}-{n}"] for n in names if f"{m.code}-{n}" in self.fields}
            out.append({"code": m.code, "title": METHOD_TITLES[m.code], "f": fields})
        return out
