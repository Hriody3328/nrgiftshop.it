"""Pricing providers (plan-005 WP2). Fixed order: base -> offer -> coupon -> shipping -> deposit.

`quote(state)` is pure. `reserve(order, quote)` / `release(order)` / `consume(order)` run inside
`place_order`, `expire_due`, `deliver` ... and are no-ops by default; plan-010 (offers) and
plan-011 (coupons) register real providers for their slot (`register_provider`) and re-check their
rows under `select_for_update`, in id order (lock-order step 5). Every user reads the chain through
`get_providers()` at call time, never from a module constant.
"""

from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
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
    CustomerRef,
    Quote,
    QuoteLine,
    QuoteState,
    shipping_fee_for,
)


class PricingProvider(Protocol):
    name: str

    def quote(self, state: QuoteState) -> None: ...
    def reserve(self, order: Any, quote: Quote) -> None: ...
    def release(self, order: Any) -> None: ...
    def consume(self, order: Any) -> None: ...


class NoopProvider:
    """Base of every provider: the three resource hooks do nothing by default."""

    name = "noop"

    def quote(self, state: QuoteState) -> None:
        return None

    def reserve(self, order: Any, quote: Quote) -> None:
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
    """No-op fallback of the `coupon` slot. The real one lives in `apps.marketing` and registers
    itself (`register_provider("coupon", ...)`); see the registry below."""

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
        goods = state.subtotal - state.coupon_discount
        threshold = ctx.settings.free_shipping_threshold
        if state.shipping_waived or (threshold is not None and goods >= threshold):
            state.shipping_waived = True
            return
        state.shipping_fee = shipping_fee_for(ctx, goods)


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

# --- the registry (plan-011 C1) ---------------------------------------------------------------
SLOTS = ("base", "offer", "coupon", "shipping", "deposit")
REGISTRABLE = ("offer", "coupon")

FactsLoader = Callable[..., Any]

_registered: dict[str, PricingProvider] = {}
_loaders: dict[str, FactsLoader] = {}
_always: set[str] = set()  # slots whose loader runs on every quote (plan-010 A5)
Registry = tuple[dict[str, PricingProvider], dict[str, FactsLoader], frozenset[str]]


def register_provider(slot: str, provider: PricingProvider) -> None:
    """Fill the `offer` or `coupon` slot (called from an app's `ready()`). The provider's `name`
    must equal the slot. Registering again replaces the previous one."""
    if slot not in REGISTRABLE:
        raise ValueError(f"slot {slot!r} cannot be registered; allowed: {REGISTRABLE}")
    if provider.name != slot:
        raise ValueError(f"provider name {provider.name!r} must equal its slot {slot!r}")
    _registered[slot] = provider


def register_facts_loader(slot: str, loader: FactsLoader, *, always: bool = False) -> None:
    """A facts loader reads the database ONCE per quote and returns frozen facts for the slot's
    provider (or None).

    Code loader (default): `loader(*, coupon_code, customer, now)`, called by `load_facts` only
    for a non-blank code; it must do no query for a code it can refuse by format alone.
    `always=True`: `loader(*, variant_ids: tuple[int, ...], now)`, called on every quote that has
    at least one variant (an empty basket costs no query)."""
    if slot not in REGISTRABLE:
        raise ValueError(f"slot {slot!r} cannot have a facts loader; allowed: {REGISTRABLE}")
    _loaders[slot] = loader
    if always:
        _always.add(slot)
    else:
        _always.discard(slot)


def get_providers() -> tuple[PricingProvider, ...]:
    """The provider chain in the fixed order base, offer, coupon, shipping, deposit. The ONLY
    accessor: read it at call time (a module-level copy would miss a later registration)."""
    defaults = {p.name: p for p in DEFAULT_PROVIDERS}
    return tuple(_registered.get(slot, defaults[slot]) for slot in SLOTS)


def load_facts(
    *,
    coupon_code: str,
    customer: CustomerRef | None,
    now: datetime,
    variant_ids: Sequence[int] = (),
) -> dict[str, Any]:
    """Run the registered facts loaders. A blank code skips the code loaders (0 queries, R6);
    `always` loaders run when `variant_ids` is not empty."""
    code = (coupon_code or "").strip()
    ids = tuple(int(i) for i in variant_ids)
    facts: dict[str, Any] = {}
    for slot, loader in _loaders.items():
        if slot in _always:
            if ids:
                facts[slot] = loader(variant_ids=ids, now=now)
        elif code:
            facts[slot] = loader(coupon_code=code, customer=customer, now=now)
    return facts


def registry_snapshot() -> Registry:
    """For tests: capture the registry so it can be put back with `registry_restore`."""
    return dict(_registered), dict(_loaders), frozenset(_always)


def registry_restore(snapshot: Registry) -> None:
    providers, loaders, always = snapshot
    _registered.clear()
    _registered.update(providers)
    _loaders.clear()
    _loaders.update(loaders)
    _always.clear()
    _always.update(always)


@contextmanager
def isolated_registry(*, empty: bool = False) -> Iterator[None]:
    """For tests: a registry change inside the block is undone on exit (`empty=True` starts
    from the no-op fallback)."""
    snap = registry_snapshot()
    if empty:
        _registered.clear()
        _loaders.clear()
        _always.clear()
    try:
        yield
    finally:
        registry_restore(snap)
