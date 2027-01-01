"""Pure order rules: no database, no Django models (plan-005 V29).

Option gating (F4, A6, D1): Guest -> A, Registered -> A and B, Verified -> A, B and C. B and C
need Pickup, or Express with the delivery CAP in `express_caps ∩ cod_caps` (empty lists mean
not allowed; Standard shipping is never B or C). C only up to `pay_later_limit`. Each option
also needs its `option_x_enabled` switch.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from django.utils.translation import gettext_noop

OPTIONS = ("A", "B", "C")
WITHDRAWAL_DAYS = 14  # the legal right of withdrawal, whatever the shop's own return window

# Reason codes the UI turns into text (`OPTION_REASONS`, translated when shown).
DISABLED = "option_disabled"
NEEDS_ACCOUNT = "needs_account"
NEEDS_VERIFIED = "needs_verified"
NEEDS_PICKUP_OR_EXPRESS = "needs_pickup_or_express"
CAP_NOT_COVERED = "cap_not_covered"
OVER_LIMIT = "over_pay_later_limit"

OPTION_REASONS = {
    DISABLED: gettext_noop("This payment option is not available right now."),
    NEEDS_ACCOUNT: gettext_noop("Log in to use this payment option."),
    NEEDS_VERIFIED: gettext_noop("This option opens after your first completed order."),
    NEEDS_PICKUP_OR_EXPRESS: gettext_noop(
        "This option is only for Pickup or Express delivery in our cash-on-delivery area."
    ),
    CAP_NOT_COVERED: gettext_noop("This option is not available for your postcode."),
    OVER_LIMIT: gettext_noop("This option is only for orders up to the pay-later limit."),
}

_LEVEL_RANK = {"guest": 0, "registered": 1, "verified": 2}
_MIN_RANK = {"A": 0, "B": 1, "C": 2}
_NEEDS_LEVEL = {"B": NEEDS_ACCOUNT, "C": NEEDS_VERIFIED}


class OptionSettings(Protocol):
    @property
    def option_a_enabled(self) -> bool: ...
    @property
    def option_b_enabled(self) -> bool: ...
    @property
    def option_c_enabled(self) -> bool: ...
    @property
    def pay_later_limit(self) -> Decimal: ...
    @property
    def express_caps(self) -> frozenset[str]: ...
    @property
    def cod_caps(self) -> frozenset[str]: ...


@dataclass(frozen=True)
class Allowed:
    pass


@dataclass(frozen=True)
class Denied:
    reason: str


def _delivery_reason(delivery_method: str, cap: str, settings: OptionSettings) -> str | None:
    if delivery_method == "pickup":
        return None
    if delivery_method != "express":
        return NEEDS_PICKUP_OR_EXPRESS
    if cap and cap in (settings.express_caps & settings.cod_caps):
        return None
    return CAP_NOT_COVERED


def delivery_reason(delivery_method: str, cap: str, settings: OptionSettings) -> str | None:
    """None when option B / C may be used with this delivery (Pickup, or Express with the CAP
    in `express_caps ∩ cod_caps`), else the reason code."""
    return _delivery_reason(delivery_method, cap, settings)


def allowed_options(
    level: str,
    delivery_method: str,
    cap: str,
    settings: OptionSettings,
    total: Decimal,
) -> dict[str, Allowed | Denied]:
    """One verdict per option. An unknown level counts as guest."""
    rank = _LEVEL_RANK.get(level, 0)
    enabled = {
        "A": settings.option_a_enabled,
        "B": settings.option_b_enabled,
        "C": settings.option_c_enabled,
    }
    out: dict[str, Allowed | Denied] = {}
    for option in OPTIONS:
        if not enabled[option]:
            out[option] = Denied(DISABLED)
        elif rank < _MIN_RANK[option]:
            out[option] = Denied(_NEEDS_LEVEL[option])
        elif option != "A" and (reason := _delivery_reason(delivery_method, cap, settings)):
            out[option] = Denied(reason)
        elif option == "C" and total > settings.pay_later_limit:
            out[option] = Denied(OVER_LIMIT)
        else:
            out[option] = Allowed()
    return out
