"""Pure builders for the coupon rule tests (no database)."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

from apps.marketing.facts import CouponFacts
from apps.marketing.provider import CouponProvider
from apps.orders.pricing import Quote, QuoteContext, QuoteItem, quote
from apps.orders.pricing_providers import BaseProvider, ShippingProvider
from apps.orders.tests.pricing_helpers import NOW, info, make_ctx

D = Decimal


def facts(**over: Any) -> CouponFacts:
    values: dict[str, Any] = {
        "coupon_id": 1,
        "code": "NATALE10",
        "status": "active",
        "kind": "percent",
        "value": D("10"),
        "max_discount": None,
        "starts_at": NOW - timedelta(days=1),
        "ends_at": None,
        "min_subtotal": None,
        "applies_to": "all",
        "max_uses": None,
        "max_uses_per_customer": 1,
        "personal": False,
        "text_it": "",
        "text_en": "",
        "stamp": "stamp-1",
        "identity_known": True,
        "recipient_match": False,
    }
    values.update(over)
    return CouponFacts(**values)


def price(
    f: CouponFacts | None,
    *items: QuoteItem,
    infos: tuple[Any, ...] = (),
    ctx_over: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
    code: str = "NATALE10",
) -> Quote:
    """Quote `items` with the real CouponProvider and the given facts."""
    ctx: QuoteContext = make_ctx(*(infos or (info(),)), settings=settings, **(ctx_over or {}))
    ctx = replace(ctx, coupon_code=code, facts={"coupon": f} if f is not None else {})
    return quote(items, ctx, providers=(BaseProvider(), CouponProvider(), ShippingProvider()))
