"""The offer pricing provider (plan-010): fills the `offer` slot of the pricing registry.

`quote` is pure (reads `ctx.facts["offer"]`, `ctx.now`); the resource hooks delegate to
`services.offer_uses` (reserve under the OfferLine row locks, release / consume).
"""

from typing import Any

from apps.core.money import quantize_money
from apps.orders.pricing import ZERO, Quote, QuoteLine, QuoteState
from apps.orders.pricing_providers import NoopProvider

from . import offer_rules
from .services import offer_uses


class OfferProvider(NoopProvider):
    name = "offer"

    def quote(self, state: QuoteState) -> None:
        facts = state.ctx.facts.get("offer")
        if not facts:
            return
        lines: list[QuoteLine] = []
        offers: list[tuple[int, int, str, str]] = []
        for ln in state.lines:
            fact = facts.get(ln.variant_id)
            if fact is None:
                lines.append(ln)
                continue
            for part in offer_rules.split_line(ln, fact, state.ctx.now):
                if part.on_offer and part.offer_line_id is not None:
                    offers.append((part.offer_line_id, part.qty, str(part.unit_price), fact.stamp))
                lines.append(part)
        if not offers:
            return
        state.lines[:] = lines
        ok = [ln for ln in lines if ln.error is None]
        state.subtotal = sum((ln.line_total for ln in ok), ZERO)  # OF10
        state.savings = sum(
            (quantize_money((ln.list_price - ln.unit_price) * ln.qty) for ln in ok), ZERO
        )
        state.offers = tuple(sorted(offers))

    def reserve(self, order: Any, quote: Quote) -> None:
        offer_uses.reserve(order, quote)

    def release(self, order: Any) -> None:
        offer_uses.release(order)

    def consume(self, order: Any) -> None:
        offer_uses.consume(order)
