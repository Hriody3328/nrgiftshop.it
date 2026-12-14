"""Pricing providers (plan-005 WP2). Fixed order: base -> offer -> coupon -> shipping -> deposit.

`quote(state)` is pure. `reserve` / `release` / `consume` take the Order inside `place_order`,
`expire_due`, `deliver` ... and are no-ops now; plan-010 (offers) and plan-011 (coupons) fill
them in and re-check their rows under `select_for_update`, in id order (lock-order step 5).
"""

from collections import Counter
from typing import Any, Protocol

from django.utils import timezone

from apps.core.money import quantize_money
from apps.shop.rules import deposit_for

from .pricing import (
    BAD_QTY,
    DUPLICATE,
    EMPTY,
    EXPRESS_CAP,
    LINE_QTY_CAP,
    ORDER_UNITS_CAP,
    SHIPPING_UNAVAILABLE,
    SHORT_STOCK,
    UNBUYABLE,
    ZERO,
    QuoteLine,
    QuoteState,
)


class PricingProvider(Protocol):
    name: str

    def quote(self, state: QuoteState) -> None: ...
    def reserve(self, order: Any) -> None: ...
    def release(self, order: Any) -> None: ...
    def consume(self, order: Any) -> None: ...


class NoopProvider:
    """Base of every provider: the three resource hooks do nothing by default."""

    name = "noop"

    def quote(self, state: QuoteState) -> None:
        return None

    def reserve(self, order: Any) -> None:
        return None

    def release(self, order: Any) -> None:
        return None

    def consume(self, order: Any) -> None:
        return None


class BaseProvider(NoopProvider):
    """Lines, caps, availability, subtotal and savings."""

    name = "base"

    def quote(self, state: QuoteState) -> None:
        ctx = state.ctx
        counts = Counter(i.variant_id for i in state.items)
        subtotal = savings = ZERO
        units = 0
        for item in state.items:
            info = ctx.variants.get(item.variant_id)
            error: str | None = None
            available: int | None = None
            if counts[item.variant_id] > 1:
                error = DUPLICATE
            elif info is None or not info.buyable:
                error = UNBUYABLE
            elif item.qty < 1:
                error = BAD_QTY
            elif item.qty > ctx.settings.max_line_qty:
                error = LINE_QTY_CAP
            elif item.qty > info.available:
                error, available = SHORT_STOCK, max(info.available, 0)
            if error is not None or info is None or info.price is None:
                state.lines.append(
                    QuoteLine(
                        item.variant_id,
                        item.qty,
                        ZERO,
                        ZERO,
                        ZERO,
                        item.gift_note,
                        item.gift_wrap,
                        error or UNBUYABLE,
                        available,
                    )
                )
                continue
            unit = quantize_money(info.price)
            listed = quantize_money(info.compare_at_price or info.price)
            listed = max(listed, unit)  # a compare-at below the price is never a saving
            line_total = quantize_money(unit * item.qty)
            subtotal += line_total
            savings += quantize_money((listed - unit) * item.qty)
            units += item.qty
            state.lines.append(
                QuoteLine(
                    item.variant_id,
                    item.qty,
                    listed,
                    unit,
                    line_total,
                    item.gift_note,
                    item.gift_wrap,
                )
            )
        state.subtotal, state.savings = subtotal, savings
        if not state.items:
            state.order_errors.append(EMPTY)
        if units > ctx.settings.max_order_units:
            state.order_errors.append(ORDER_UNITS_CAP)


class OfferProvider(NoopProvider):
    """Hook for plan-010 (offer prices and offer qty). Does nothing yet."""

    name = "offer"


class CouponProvider(NoopProvider):
    """Hook for plan-011. A real one calls `state.apply_discount(...)`, sets
    `state.shipping_waived` for a free-shipping coupon and fills `coupon_share`."""

    name = "coupon"


class ShippingProvider(NoopProvider):
    """Fee of the chosen active method; free from the threshold; Express only in its CAPs."""

    name = "shipping"

    def quote(self, state: QuoteState) -> None:
        ctx = state.ctx
        method = ctx.methods.get(ctx.delivery_method)
        if method is None or not method.active:
            state.shipping_error = SHIPPING_UNAVAILABLE
            return
        if ctx.delivery_method == "express":
            if ctx.cap not in ctx.settings.express_caps:
                state.shipping_error = EXPRESS_CAP
                return
            if method.cutoff_time is not None:
                state.express_after_cutoff = timezone.localtime(ctx.now).time() > method.cutoff_time
        if state.subtotal <= 0 or ctx.delivery_method == "pickup":
            return  # nothing to ship, or the customer collects
        threshold = ctx.settings.free_shipping_threshold
        if state.shipping_waived or (
            threshold is not None and state.subtotal - state.coupon_discount >= threshold
        ):
            state.shipping_waived = True
            return
        state.shipping_fee = quantize_money(method.fee)


class DepositProvider(NoopProvider):
    """The deposit exists for option B only (frozen on the order at placement)."""

    name = "deposit"

    def quote(self, state: QuoteState) -> None:
        total = state.total
        if state.ctx.payment_option != "B" or total <= 0:
            return
        s = state.ctx.settings
        state.deposit = deposit_for(
            total, pct=s.deposit_pct, minimum=s.deposit_min, full_below=s.deposit_full_below
        )


DEFAULT_PROVIDERS: tuple[PricingProvider, ...] = (
    BaseProvider(),
    OfferProvider(),
    CouponProvider(),
    ShippingProvider(),
    DepositProvider(),
)
