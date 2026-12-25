"""Turn settings activity-log rows into readable lines ("Deposit %: 30 → 35")."""

from typing import Any

from django.utils.translation import gettext, gettext_lazy

from apps.accounts.models import Role
from apps.audit.models import ActivityLog

FIELD_LABELS = {
    "shop_name": gettext_lazy("Shop name"),
    "legal_name": gettext_lazy("Legal name"),
    "vat_number": gettext_lazy("VAT number (P.IVA)"),
    "address_street": gettext_lazy("Street and number"),
    "address_cap": gettext_lazy("CAP"),
    "address_city": gettext_lazy("City"),
    "address_province": gettext_lazy("Province"),
    "phone": gettext_lazy("Phone"),
    "email": gettext_lazy("Email"),
    "opening_hours_it": gettext_lazy("Opening hours (Italian)"),
    "opening_hours_en": gettext_lazy("Opening hours (English)"),
    "whatsapp": gettext_lazy("WhatsApp number"),
    "instagram_url": gettext_lazy("Instagram link"),
    "facebook_url": gettext_lazy("Facebook link"),
    "free_shipping_threshold": gettext_lazy("Free shipping from (€)"),
    "option_a_enabled": gettext_lazy("Pay in full (PayPal)"),
    "manual_confirm_enabled": gettext_lazy("Manual confirm (deposit / pay later)"),
    "option_b_enabled": gettext_lazy("Deposit + cash on delivery"),
    "option_c_enabled": gettext_lazy("Pay later"),
    "deposit_pct": gettext_lazy("Deposit (%)"),
    "deposit_min": gettext_lazy("Minimum deposit (€)"),
    "deposit_full_below": gettext_lazy("Full payment when the total is up to (€)"),
    "pay_later_limit": gettext_lazy("Pay-later limit (€)"),
    "purchase_rates_include_vat": gettext_lazy("Purchase prices include IVA"),
    "ab_expiry_minutes": gettext_lazy("Unpaid PayPal order expires after (minutes)"),
    "c_expiry_hours": gettext_lazy("Pay-later order waits for confirmation (hours)"),
    "max_open_unpaid": gettext_lazy("Open unpaid orders per customer"),
    "max_line_qty": gettext_lazy("Most units of one item per order"),
    "max_order_units": gettext_lazy("Most units in one order"),
    "refused_deposit_default": gettext_lazy("Deposit when a delivery is refused"),
    "tax_free_min": gettext_lazy("Tax Free minimum sale (€)"),
    "tax_free_operators": gettext_lazy("Tax Free operators"),
    "return_window_days": gettext_lazy("Return window (days)"),
}
METHOD_LABELS = {
    "standard": gettext_lazy("Standard"),
    "express": gettext_lazy("Express"),
    "pickup": gettext_lazy("Pickup"),
}
METHOD_FIELDS = {
    "name_it": gettext_lazy("Name (Italian)"),
    "name_en": gettext_lazy("Name (English)"),
    "fee": gettext_lazy("Fee (€)"),
    "active": gettext_lazy("Offer this method"),
    "cutoff_time": gettext_lazy("Cut-off time"),
    "cost_to_shop": gettext_lazy("Cost to the shop (€)"),
    "carrier": gettext_lazy("Carrier"),
}
CAP_LABELS = {
    "express": gettext_lazy("Express CAPs"),
    "cod": gettext_lazy("Cash on delivery CAPs"),
}
EMPTY = "—"


def _value(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or EMPTY
    if isinstance(value, bool):
        return gettext("Yes") if value else gettext("No")
    if value is None or value == "":
        return EMPTY
    return str(value)


def _change(label: object, old: Any, new: Any) -> str:
    return f"{label}: {_value(old)} → {_value(new)}"


def _logo_line(old: str, new: str) -> str:
    if old and new:
        return gettext("Logo: replaced")
    return gettext("Logo: added") if new else gettext("Logo: removed")


def lines_for(entry: ActivityLog) -> list[str]:
    """One line per changed value, in a stable order."""
    data = entry.data or {}
    lines: list[str] = []
    for field, pair in (data.get("changes") or {}).items():
        old, new = pair
        if field == "logo":
            lines.append(_logo_line(old, new))
        else:
            lines.append(_change(FIELD_LABELS.get(field, field), old, new))
    for code, diff in (data.get("methods") or {}).items():
        for field, (old, new) in diff.items():
            label = f"{METHOD_LABELS.get(code, code)} · {METHOD_FIELDS.get(field, field)}"
            lines.append(_change(label, old, new))
    for kind, diff in (data.get("caps") or {}).items():
        parts = []
        if diff.get("added"):
            parts.append(gettext("added %(caps)s") % {"caps": ", ".join(diff["added"])})
        if diff.get("removed"):
            parts.append(gettext("removed %(caps)s") % {"caps": ", ".join(diff["removed"])})
        lines.append(f"{CAP_LABELS.get(kind, kind)}: {'; '.join(parts)}")
    return lines


def actor_name(entry: ActivityLog) -> str:
    actor = entry.actor
    if actor is None:
        return gettext("System")
    return actor.full_name or gettext(Role(actor.role).label)
