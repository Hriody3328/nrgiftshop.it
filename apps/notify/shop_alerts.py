"""Alert the other active owners when the Payments page changes (registered in `ready()`)."""

from typing import Any

from django.utils import translation
from django.utils.translation import gettext, gettext_lazy

from apps.accounts.language import language_of
from apps.accounts.models import Role, User
from apps.shop.selectors import get_settings

from .services import notify

# These msgids match the history page labels, so they share their translations.
_LABELS = {
    "manual_confirm_enabled": gettext_lazy("Manual confirm (deposit / pay later)"),
    "option_b_enabled": gettext_lazy("Deposit + cash on delivery"),
    "option_c_enabled": gettext_lazy("Pay later"),
    "deposit_pct": gettext_lazy("Deposit (%)"),
    "deposit_min": gettext_lazy("Minimum deposit (€)"),
    "deposit_full_below": gettext_lazy("Full payment when the total is up to (€)"),
    "pay_later_limit": gettext_lazy("Pay-later limit (€)"),
    "purchase_rates_include_vat": gettext_lazy("Purchase prices include IVA"),
    "cod_caps": gettext_lazy("Cash on delivery CAPs"),
    "ab_expiry_minutes": gettext_lazy("Unpaid PayPal order expires after (minutes)"),
    "c_expiry_hours": gettext_lazy("Pay-later order waits for confirmation (hours)"),
    "max_open_unpaid": gettext_lazy("Open unpaid orders per customer"),
    "max_line_qty": gettext_lazy("Most units of one item per order"),
    "max_order_units": gettext_lazy("Most units in one order"),
    "refused_deposit_default": gettext_lazy("Deposit when a delivery is refused"),
    "tax_free_min": gettext_lazy("Tax Free minimum sale (€)"),
    "tax_free_operators": gettext_lazy("Tax Free operators"),
}


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return gettext("on") if value else gettext("off")
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def _line(field: str, old: Any, new: Any) -> str:
    label = str(_LABELS.get(field, field))
    if field == "cod_caps":  # the hook sends [removed, added]
        parts = []
        if new:
            parts.append(gettext("added %(caps)s") % {"caps": ", ".join(new)})
        if old:
            parts.append(gettext("removed %(caps)s") % {"caps": ", ".join(old)})
        return f"{label}: {'; '.join(parts)}"
    return f"{label}: {_value(old)} -> {_value(new)}"


def alert_owners_on_payments_change(
    section: str, actor_id: int | None, changes: dict[str, list[Any]]
) -> None:
    """Runs inside the saving transaction: a rolled-back save sends nothing."""
    if section != "payments":
        return
    shop = get_settings().shop_name
    owners = User.objects.filter(role=Role.OWNER, is_active=True).exclude(pk=actor_id)
    for owner in owners:
        with translation.override(language_of(owner)):
            title = gettext("%(shop)s: payment settings changed") % {"shop": shop}
            message = "\n".join(_line(field, old, new) for field, (old, new) in changes.items())
        notify(template="generic", user=owner, context={"title": title, "message": message})
