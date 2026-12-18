"""The coupon pricing provider (plan-011): fills the `coupon` slot of the pricing registry.

`quote` is pure (reads `ctx.facts["coupon"]`, `ctx.now`); the resource hooks delegate to
`services.uses` (reserve under the Coupon row lock, release / consume without it).
"""

from dataclasses import replace
from typing import Any

from apps.orders.pricing import Quote, QuoteState
from apps.orders.pricing_providers import NoopProvider

from . import rules
from .services import uses


class CouponProvider(NoopProvider):
    name = "coupon"

    def quote(self, state: QuoteState) -> None:
        ctx = state.ctx
        if not ctx.coupon_code:
            return
        facts = ctx.facts.get("coupon")
        outcome = rules.evaluate(facts, tuple(state.lines), state.subtotal, ctx)
        if outcome.error is not None:
            state.coupon_error = outcome.error
            state.notes.extend(outcome.notes)
            return
        if facts is None:  # an applied outcome always has facts
            return
        if outcome.discount > 0:
            state.apply_discount(outcome.discount)
            state.lines[:] = [
                replace(ln, coupon_share=sh)
                for ln, sh in zip(state.lines, outcome.shares, strict=True)
            ]
        if outcome.shipping_waived > 0:
            state.shipping_waived = True
            state.coupon_shipping_waived = outcome.shipping_waived
        state.coupon_code = facts.code
        state.coupon_stamp = facts.stamp
        state.notes.extend(outcome.notes)

    def reserve(self, order: Any, quote: Quote) -> None:
        uses.reserve(order, quote)

    def release(self, order: Any) -> None:
        uses.release(order)

    def consume(self, order: Any) -> None:
        uses.consume(order)
