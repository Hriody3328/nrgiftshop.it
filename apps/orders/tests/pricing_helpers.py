"""Builders for pure pricing tests (no database)."""

from dataclasses import replace
from datetime import UTC, datetime, time
from decimal import Decimal
from typing import Any

from apps.orders.pricing import (
    ZERO,
    QuoteContext,
    QuoteItem,
    QuoteState,
    SettingsSnapshot,
    ShippingInfo,
    VariantInfo,
    coupon_share,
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
        if state.coupon_discount > 0:  # spread over the lines like the real provider (K7)
            shares = coupon_share(state.coupon_discount, [ln.line_total for ln in state.lines])
            state.lines[:] = [
                replace(ln, coupon_share=sh) for ln, sh in zip(state.lines, shares, strict=True)
            ]
            state.coupon_code = "FIXED"


class FakeCoupon(NoopProvider):
    """A registry-ready stand-in for the marketing provider (plan-011 C1 tests). Facts come from
    `ctx.facts["coupon"]` (a dict with `code`, `percent`, `error`, `stamp`); it records the
    resource hooks so tests can see who was called with what."""

    name = "coupon"

    def __init__(self, fail_reserve: str = "") -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fail_reserve = fail_reserve

    @staticmethod
    def loader(*, coupon_code: str, customer: Any, now: Any) -> dict[str, Any] | None:
        table = {
            "TEN": {"code": "TEN", "percent": D("10"), "stamp": "s1"},
            "EXPIRED": {"code": "EXPIRED", "error": "expired"},
        }
        return table.get(coupon_code.strip().upper())

    def quote(self, state: QuoteState) -> None:
        facts = state.ctx.facts.get("coupon")
        if facts is None:
            if state.ctx.coupon_code:
                state.coupon_error = "invalid"
            return
        if facts.get("error"):
            state.coupon_error = facts["error"]
            return
        discount = state.subtotal * facts["percent"] / 100
        state.apply_discount(discount)
        if state.coupon_discount > 0:
            shares = coupon_share(state.coupon_discount, [ln.line_total for ln in state.lines])
            state.lines[:] = [
                replace(ln, coupon_share=sh) for ln, sh in zip(state.lines, shares, strict=True)
            ]
            state.coupon_code, state.coupon_stamp = facts["code"], facts["stamp"]

    def reserve(self, order: Any, quote: Any) -> None:
        self.calls.append(("reserve", (order.pk, quote.coupon_code)))
        if self.fail_reserve:
            from apps.orders.errors import CouponRefused

            raise CouponRefused(code=self.fail_reserve)

    def release(self, order: Any) -> None:
        self.calls.append(("release", order.pk))

    def consume(self, order: Any) -> None:
        self.calls.append(("consume", order.pk))


class FakeOffer(NoopProvider):
    """A registry-ready stand-in for the marketing offer provider (plan-010 OF-B tests).

    `plan` maps a variant id to `(offer_line_id, n, offer_price, stamp, split)`. For such a
    variant the (error-free, single) line becomes an offer part of `min(n, qty)` units at the
    offer price, followed by a normal part with the rest (OF8). Subtotal and savings are
    recomputed (OF10) and `state.offers` is filled. The facts come from `always` loader
    `FakeOffer.loader_for(plan)`, or straight from `plan` when the context has none.
    `calls` records reserve / release / consume."""

    name = "offer"

    def __init__(self, plan: dict[int, tuple[int, int, str, str, str]] | None = None) -> None:
        self.plan = dict(plan or {})
        self.calls: list[tuple[str, Any]] = []
        self.fail_reserve = ""

    def loader(self, *, variant_ids: tuple[int, ...], now: Any) -> dict[int, Any]:
        self.calls.append(("loader", variant_ids))
        return {v: self.plan[v] for v in variant_ids if v in self.plan}

    def quote(self, state: QuoteState) -> None:
        facts = state.ctx.facts.get("offer")
        plan = facts if facts is not None else self.plan
        lines: list[Any] = []
        offers: list[tuple[int, int, str, str]] = []
        for ln in state.lines:
            entry = plan.get(ln.variant_id)
            if ln.error is not None or entry is None:
                lines.append(ln)
                continue
            line_id, n, price, stamp, split = entry
            n = min(n, ln.qty)
            if n <= 0:
                lines.append(ln)
                continue
            unit = D(price)
            lines.append(
                replace(
                    ln,
                    qty=n,
                    unit_price=unit,
                    line_total=unit * n,
                    on_offer=True,
                    offer_line_id=line_id,
                    offer_split=split if n < ln.qty else "",
                )
            )
            offers.append((line_id, n, str(unit), stamp))
            if n < ln.qty:
                rest = ln.qty - n
                lines.append(replace(ln, qty=rest, line_total=ln.unit_price * rest))
        state.lines[:] = lines
        ok = [ln for ln in lines if ln.error is None]
        state.subtotal = sum((ln.line_total for ln in ok), ZERO)
        state.savings = sum(((ln.list_price - ln.unit_price) * ln.qty for ln in ok), ZERO)
        state.offers = tuple(sorted(offers))

    def reserve(self, order: Any, quote: Any) -> None:
        rows = list(order.lines.order_by("position"))
        pairs = list(zip(rows, quote.lines, strict=True))  # OF16 / A14
        for row, ql in pairs:
            assert (row.variant_id, row.qty, row.unit_price) == (
                ql.variant_id,
                ql.qty,
                ql.unit_price,
            )
            assert ql.on_offer == (ql.offer_line_id is not None)
        self.calls.append(
            ("reserve", [(row.pk, ql.offer_line_id) for row, ql in pairs if ql.on_offer])
        )
        if self.fail_reserve:
            from apps.orders.errors import OfferChanged

            raise OfferChanged(reason=self.fail_reserve)

    def release(self, order: Any) -> None:
        self.calls.append(("release", order.pk))

    def consume(self, order: Any) -> None:
        self.calls.append(("consume", order.pk))
