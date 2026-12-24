"""System checks: with `apps.marketing` installed the pricing registry's `coupon` and `offer` slots
must hold the real providers, not the no-op fallbacks (plan-011 Approach CT15, plan-010)."""

from typing import Any

from django.core.checks import Error, Tags, register

from apps.orders import pricing_providers


def _slot(name: str) -> Any:
    return next(p for p in pricing_providers.get_providers() if p.name == name)


def check_coupon_slot(app_configs: Any = None, **kwargs: Any) -> list[Error]:
    if type(_slot("coupon")) is pricing_providers.CouponProvider:
        return [
            Error(
                "apps.marketing is installed but the pricing registry's coupon slot holds the "
                "no-op provider: coupons would never apply.",
                hint="MarketingConfig.ready() must call register_provider('coupon', ...).",
                id="marketing.E001",
            )
        ]
    return []


def check_offer_slot(app_configs: Any = None, **kwargs: Any) -> list[Error]:
    if type(_slot("offer")) is pricing_providers.OfferProvider:
        return [
            Error(
                "apps.marketing is installed but the pricing registry's offer slot holds the "
                "no-op provider: offers would never apply.",
                hint="MarketingConfig.ready() must call register_provider('offer', ...).",
                id="marketing.E002",
            )
        ]
    return []


def register_checks() -> None:
    register(Tags.models)(check_coupon_slot)
    register(Tags.models)(check_offer_slot)
