"""Builders for pure pricing tests (no database)."""

from dataclasses import replace
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Any

from apps.orders.pricing import (
    QuoteContext,
    QuoteItem,
    QuoteState,
    SettingsSnapshot,
    ShippingInfo,
    VariantInfo,
)
from apps.orders.pricing_providers import NoopProvider

D = Decimal
NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

SETTINGS = SettingsSnapshot(
    free_shipping_threshold=D("60.00"),
    deposit_pct=30,
    deposit_min=D("10.00"),
    deposit_full_below=D("0.00"),
    pay_later_limit=D("150.00"),
    option_a_enabled=True,
    option_b_enabled=True,
    option_c_enabled=True,
    max_line_qty=10,
    max_order_units=30,
    express_caps=frozenset({"50100", "50121"}),
    cod_caps=frozenset({"50100", "50019"}),
    payments_updated_at=NOW,
    shipping_updated_at=NOW,
)

METHODS = {
    "standard": ShippingInfo("standard", D("5.90"), True),
    "express": ShippingInfo("express", D("9.90"), True, time(12, 0)),
    "pickup": ShippingInfo("pickup", D("3.00"), True),
}


def info(variant_id: int = 1, price: str | None = "10.00", **over: Any) -> VariantInfo:
    values: dict[str, Any] = {
        "variant_id": variant_id,
        "price": D(price) if price is not None else None,
        "compare_at_price": None,
        "variant_active": True,
        "product_active": True,
        "category_active": True,
        "available": 100,
    }
    values.update(over)
    return VariantInfo(**values)


def make_ctx(
    *infos: VariantInfo, settings: dict[str, Any] | None = None, **over: Any
) -> QuoteContext:
    variants = {i.variant_id: i for i in (infos or (info(),))}
    values: dict[str, Any] = {
        "variants": variants,
        "settings": replace(SETTINGS, **(settings or {})),
        "methods": dict(METHODS),
        "delivery_method": "standard",
        "cap": "50100",
        "payment_option": "A",
        "now": NOW,
        "level": "verified",
    }
    values.update(over)
    return QuoteContext(**values)


def item(variant_id: int = 1, qty: int = 1, **kw: Any) -> QuoteItem:
    return QuoteItem(variant_id, qty, **kw)


class FixedDiscount(NoopProvider):
    """A stand-in coupon provider: takes a fixed amount off (and may waive shipping)."""

    name = "coupon"

    def __init__(self, amount: Decimal, waive: bool = False) -> None:
        self.amount, self.waive = amount, waive

    def quote(self, state: QuoteState) -> None:
        state.apply_discount(self.amount)
        state.shipping_waived = self.waive
