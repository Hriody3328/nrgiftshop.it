"""Reads for shop settings. Never writes (the settings row is created by the seed migration)."""

from decimal import Decimal

from django.db.models import QuerySet
from django.utils.translation import gettext_noop

from apps.audit.models import ActivityLog
from apps.core.money import format_eur

from .models import CapKind, CapZone, ShippingMethod, ShopSettings
from .rules import deposit_for

SECTIONS = ("shop", "shipping", "payments")
EXAMPLE_TOTAL = Decimal("60.00")
LOW_DEPOSIT_WARNING = Decimal("5.00")
HIGH_PAY_LATER_LIMIT = Decimal("1000.00")


def get_settings() -> ShopSettings:
    return ShopSettings.objects.get(pk=1)


def shipping_methods() -> list[ShippingMethod]:
    return list(ShippingMethod.objects.order_by("sort", "id"))


def cap_list(kind: str) -> list[str]:
    return list(CapZone.objects.filter(kind=kind).order_by("cap").values_list("cap", flat=True))


def _plural_warning(outside: int) -> str:
    if outside == 1:
        return (
            "1 COD CAP is not in the Express list "
            "(payment options B and C are impossible there, D1)."
        )
    return (
        f"{outside} COD CAPs are not in the Express list "
        "(payment options B and C are impossible there, D1)."
    )


def warnings_for(
    section: str,
    *,
    row: ShopSettings | None = None,
    methods: list[ShippingMethod] | None = None,
) -> list[str]:
    """Plain-English warnings for a settings page (the page may translate them).

    A caller that already read the settings row or the shipping methods passes them in."""
    if section not in SECTIONS:
        raise ValueError(f"Unknown settings section: {section}")
    s = row if row is not None else get_settings()
    methods = methods if methods is not None else shipping_methods()
    out: list[str] = []
    express_caps = set(cap_list(CapKind.EXPRESS))
    cod_caps = set(cap_list(CapKind.COD))
    express = next((m for m in methods if m.code == "express"), None)
    pickup = next((m for m in methods if m.code == "pickup"), None)
    if section == "shipping" and express and express.active and not express_caps:
        out.append(gettext_noop("Express is on but has no CAPs: it is offered to nobody."))
    if section in ("shipping", "payments"):
        outside = len(cod_caps - express_caps)
        if outside:
            out.append(_plural_warning(outside))
        if s.option_b_enabled or s.option_c_enabled:
            pickup_on = bool(pickup and pickup.active)
            express_ok = bool(express and express.active and (cod_caps & express_caps))
            if not pickup_on and not express_ok:
                out.append(
                    gettext_noop(
                        "Options B and C cannot be used: Pickup is off and no Express CAP is "
                        "also a cash-on-delivery CAP (D1)."
                    )
                )
    if section == "payments":
        if (s.option_b_enabled or s.option_c_enabled) and not cod_caps:
            out.append(
                gettext_noop(
                    "The cash-on-delivery CAP list is empty: options B and C work only with Pickup."
                )
            )
        if s.option_b_enabled:
            deposit = deposit_for(
                EXAMPLE_TOTAL,
                pct=s.deposit_pct,
                minimum=s.deposit_min,
                full_below=s.deposit_full_below,
            )
            out.append(
                f"Example: {format_eur(EXAMPLE_TOTAL)} order -> deposit {format_eur(deposit)}"
                f" - on delivery {format_eur(EXAMPLE_TOTAL - deposit)}"
            )
            if deposit < LOW_DEPOSIT_WARNING:
                out.append(
                    f"The deposit on a {format_eur(EXAMPLE_TOTAL)} order is under "
                    f"{format_eur(LOW_DEPOSIT_WARNING)}: risky for cash on delivery."
                )
        if s.pay_later_limit > HIGH_PAY_LATER_LIMIT:
            out.append(f"The pay-later limit is above {format_eur(HIGH_PAY_LATER_LIMIT)}.")
    return out


def settings_history(section: str) -> QuerySet[ActivityLog]:
    """Settings changes of one page, newest first."""
    if section not in SECTIONS:
        raise ValueError(f"Unknown settings section: {section}")
    return ActivityLog.objects.filter(
        action="shop.settings_changed", object_type="shop.settings", data__section=section
    ).select_related("actor")
