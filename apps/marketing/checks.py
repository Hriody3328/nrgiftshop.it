"""System check: with `apps.marketing` installed the pricing registry's `coupon` slot must hold
the real provider, not the no-op fallback (plan-011 Approach, CT15)."""

from typing import Any

from django.core.checks import Error, Tags, register

from apps.orders import pricing_providers


def check_coupon_slot(app_configs: Any = None, **kwargs: Any) -> list[Error]:
    provider = next(p for p in pricing_providers.get_providers() if p.name == "coupon")
    if type(provider) is pricing_providers.CouponProvider:
        return [
            Error(
                "apps.marketing is installed but the pricing registry's coupon slot holds the "
                "no-op provider: coupons would never apply.",
                hint="MarketingConfig.ready() must call register_provider('coupon', ...).",
                id="marketing.E001",
            )
        ]
    return []


def register_checks() -> None:
    register(Tags.models)(check_coupon_slot)
