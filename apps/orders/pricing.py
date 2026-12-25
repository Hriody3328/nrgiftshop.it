"""The one pricing engine (plan-005 WP2, F2, O13): `quote(items, ctx) -> Quote`.

`quote` is PURE: it reads only its arguments and writes nothing. The cart / checkout layer
loads the facts into a `QuoteContext` (`selectors.build_context`) and the same numbers then
reach the drawer, the checkout page, the order and PayPal. Money is `Decimal`, 2 places,
`ROUND_HALF_UP`, EUR. No cost column ever appears here.

The providers that fill a quote (base, offer, coupon, shipping, deposit) are in
`pricing_providers`; they run in that fixed order.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from apps.core.money import quantize_money

from .rules import Allowed, Denied, OptionSettings, allowed_options

if TYPE_CHECKING:
    from .models import OrderLine
    from .pricing_providers import PricingProvider

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

# line error codes
UNBUYABLE = "unbuyable"
BAD_QTY = "bad_qty"
LINE_QTY_CAP = "line_qty_cap"
SHORT_STOCK = "short_stock"
DUPLICATE = "duplicate_item"
# order / shipping / option error codes
ORDER_UNITS_CAP = "order_units_cap"
EMPTY = "empty"
SHIPPING_UNAVAILABLE = "shipping_unavailable"
EXPRESS_CAP = "express_cap"
UNKNOWN_OPTION = "unknown_option"


@dataclass(frozen=True)
class QuoteItem:
    variant_id: int
    qty: int
    gift_note: str = ""
    gift_wrap: bool = False


@dataclass(frozen=True)
class VariantInfo:
    """What the engine needs to know about one variant (loaded by the caller)."""

    variant_id: int
    price: Decimal | None
    compare_at_price: Decimal | None
    variant_active: bool
    product_active: bool
    category_active: bool
    available: int  # on_hand - reserved
    product_id: int = 0  # coupon scope (plan-011 K4)
    category_id: int = 0

    @property
    def buyable(self) -> bool:
        return (
            self.variant_active
            and self.product_active
            and self.category_active
            and self.price is not None
            and self.price > 0
        )


@dataclass(frozen=True)
class ShippingInfo:
    code: str
    fee: Decimal
    active: bool
    cutoff_time: time | None = None


@dataclass(frozen=True)
class SettingsSnapshot:
    """The settings the engine reads, frozen at one moment (also satisfies `OptionSettings`)."""

    free_shipping_threshold: Decimal | None
    deposit_pct: int
    deposit_min: Decimal
    deposit_full_below: Decimal
    pay_later_limit: Decimal
    option_a_enabled: bool
    option_b_enabled: bool
    option_c_enabled: bool
    max_line_qty: int
    max_order_units: int
    express_caps: frozenset[str]
    cod_caps: frozenset[str]
    payments_updated_at: datetime
    shipping_updated_at: datetime


@dataclass(frozen=True)
class CustomerRef:
    """Who is buying, for per-customer coupon rules (plan-011 D12). `emails` holds the account
    email and the order email (staff may type any); `orders` never derives keys from them."""

    user_id: int | None = None
    emails: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuoteContext:
    variants: Mapping[int, VariantInfo]
    settings: SettingsSnapshot
    methods: Mapping[str, ShippingInfo]
    delivery_method: str
    cap: str
    payment_option: str
    now: datetime
    level: str = "guest"
    coupon_code: str = ""  # what the shopper typed (stripped); the coupon provider validates it
    customer: CustomerRef | None = None
    facts: Mapping[str, Any] = field(default_factory=dict)  # slot -> frozen facts (loaders)


@dataclass(frozen=True)
class QuoteLine:
    variant_id: int
    qty: int
    list_price: Decimal
    unit_price: Decimal
    line_total: Decimal
    gift_note: str = ""
    gift_wrap: bool = False
    error: str | None = None
    available: int | None = None  # set with SHORT_STOCK ("only N left")
    on_offer: bool = False  # filled by the offer provider (plan-010); coupons skip such lines
    offer_line_id: int | None = None  # opaque id of the offer line pricing this part (plan-010)
    offer_split: str = ""  # on the offer part: "left" (offer qty left) / "max" (per-order max)
    coupon_share: Decimal = ZERO  # this line's part of `coupon_discount` (K7)


@dataclass(frozen=True)
class Quote:
    lines: tuple[QuoteLine, ...]
    subtotal: Decimal
    savings: Decimal
    coupon_discount: Decimal
    shipping_fee: Decimal
    shipping_waived: bool
    total: Decimal
    deposit: Decimal  # 0 unless option B
    delivery_method: str
    payment_option: str
    express_after_cutoff: bool
    shipping_error: str | None
    option_error: str | None
    order_errors: tuple[str, ...]
    options: Mapping[str, Allowed | Denied]
    payments_stamp: str
    shipping_stamp: str
    coupon_code: str = ""  # set only when a coupon APPLIED (K14)
    coupon_stamp: str = ""  # the coupon row's `updated_at`, re-checked under lock (K16)
    coupon_error: str | None = None  # why a typed code did not apply (message key)
    notes: tuple[str, ...] = ()  # soft notes, e.g. "pending", "shipping_no_longer_free"
    coupon_shipping_waived: Decimal = ZERO  # shipping a free-shipping coupon waived (R3)
    # sorted (offer_line_id, qty, unit_price, stamp) of the offer parts; set by the offer provider
    offers: tuple[tuple[int, int, str, str], ...] = ()

    @property
    def total_savings(self) -> Decimal:
        """ "You save": offer savings plus the coupon (K29)."""
        return quantize_money(self.savings + self.coupon_discount)

    @property
    def ok(self) -> bool:
        return (
            bool(self.lines)
            and all(ln.error is None for ln in self.lines)
            and self.shipping_error is None
            and self.option_error is None
            and not self.order_errors
            and self.total > 0
        )


@dataclass
class QuoteState:
    """Scratch space the providers fill in order. Internal to one `quote()` call."""

    ctx: QuoteContext
    items: Sequence[QuoteItem]
    lines: list[QuoteLine] = field(default_factory=list)
    subtotal: Decimal = ZERO
    savings: Decimal = ZERO
    coupon_discount: Decimal = ZERO
    shipping_fee: Decimal = ZERO
    shipping_waived: bool = False
    shipping_error: str | None = None
    express_after_cutoff: bool = False
    deposit: Decimal = ZERO
    order_errors: list[str] = field(default_factory=list)
    coupon_code: str = ""
    coupon_stamp: str = ""
    coupon_error: str | None = None
    notes: list[str] = field(default_factory=list)
    coupon_shipping_waived: Decimal = ZERO
    offers: tuple[tuple[int, int, str, str], ...] = ()

    @property
    def total(self) -> Decimal:
        return quantize_money(self.subtotal - self.coupon_discount + self.shipping_fee)

    def apply_discount(self, amount: Decimal) -> None:
        """Set the order discount (offer / coupon providers). It never takes the goods below
        one cent, so the total stays above zero (DB CHECK `total > 0`)."""
        cap = max(self.subtotal - CENT, ZERO)
        self.coupon_discount = min(max(quantize_money(amount), ZERO), cap)


def shipping_fee_for(ctx: QuoteContext, goods_total: Decimal) -> Decimal:
    """The fee the chosen method charges for `goods_total` (goods after discount): 0 when there is
    nothing to ship (pickup, no goods), the method is unavailable, Express is outside its CAPs or
    the free-shipping threshold is met. Pure; the shipping provider charges this, a free-shipping
    coupon waives this (R3)."""
    method = ctx.methods.get(ctx.delivery_method)
    if method is None or not method.active or goods_total <= 0 or ctx.delivery_method == "pickup":
        return ZERO
    if ctx.delivery_method == "express" and ctx.cap not in ctx.settings.express_caps:
        return ZERO
    threshold = ctx.settings.free_shipping_threshold
    if threshold is not None and goods_total >= threshold:
        return ZERO
    return quantize_money(method.fee)


def coupon_share(discount: Decimal, line_totals: Sequence[Decimal]) -> list[Decimal]:
    """Split `discount` over the lines in proportion to their totals, largest remainder in cents:
    the shares add up to the discount exactly and no share exceeds its line total."""
    cents = int(quantize_money(discount) * 100)
    weights = [int(quantize_money(t) * 100) for t in line_totals]
    whole = sum(weights)
    if cents < 0 or cents > whole or any(w < 0 for w in weights):
        raise ValueError("discount must be between 0 and the sum of the line totals")
    if cents == 0 or whole == 0:
        return [ZERO for _ in weights]
    floors = [cents * w // whole for w in weights]
    remainders = [cents * w % whole for w in weights]
    left = cents - sum(floors)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in order[:left]:
        floors[i] += 1
    return [Decimal(c) / 100 for c in floors]


def unit_values(unit_price: Decimal, qty: int, share: Decimal) -> list[Decimal]:
    """What each unit of a sold line was paid for (plan-012): the line net (`unit_price * qty`
    minus its coupon share) split by largest remainder, so the extra cents sit on the first
    units and the values add up to the net exactly."""
    cents = int(quantize_money(unit_price * qty - share) * 100)
    if qty < 1 or cents < 0:
        raise ValueError("a line needs units and a net of zero or more")
    base, extra = divmod(cents, qty)
    return [Decimal(base + (i < extra)) / 100 for i in range(qty)]


def units_value(line: "OrderLine", first_unit: int, n: int) -> Decimal:
    """The value of `n` units of an order line from unit `first_unit` (1-based). Each unit has one
    fixed value, so partial returns never give back more than the line paid."""
    if first_unit < 1 or n < 0 or first_unit - 1 + n > line.qty:
        raise ValueError("no such units on the line")
    values = unit_values(line.unit_price, line.qty, line.coupon_share)
    return quantize_money(sum(values[first_unit - 1 : first_unit - 1 + n], ZERO))


def quote(
    items: Sequence[QuoteItem],
    ctx: QuoteContext,
    providers: Sequence["PricingProvider"] | None = None,
) -> Quote:
    """Price a basket. Pure and deterministic; the same input gives the same Quote."""
    from .pricing_providers import get_providers  # circular: providers use these types

    state = QuoteState(ctx=ctx, items=items)
    for provider in providers if providers is not None else get_providers():
        provider.quote(state)
    total = state.total
    options = allowed_options(ctx.level, ctx.delivery_method, ctx.cap, ctx.settings, total)
    verdict = options.get(ctx.payment_option)
    if verdict is None:
        option_error: str | None = UNKNOWN_OPTION
    elif isinstance(verdict, Denied):
        option_error = verdict.reason
    else:
        option_error = None
    return Quote(
        lines=tuple(state.lines),
        subtotal=state.subtotal,
        savings=state.savings,
        coupon_discount=state.coupon_discount,
        shipping_fee=state.shipping_fee,
        shipping_waived=state.shipping_waived,
        total=total,
        deposit=state.deposit,
        delivery_method=ctx.delivery_method,
        payment_option=ctx.payment_option,
        express_after_cutoff=state.express_after_cutoff,
        shipping_error=state.shipping_error,
        option_error=option_error,
        order_errors=tuple(state.order_errors),
        options=options,
        payments_stamp=ctx.settings.payments_updated_at.isoformat(),
        shipping_stamp=ctx.settings.shipping_updated_at.isoformat(),
        coupon_code=state.coupon_code,
        coupon_stamp=state.coupon_stamp,
        coupon_error=state.coupon_error,
        notes=tuple(state.notes),
        coupon_shipping_waived=state.coupon_shipping_waived,
        offers=tuple(sorted(state.offers)),
    )


__all__ = [
    "CustomerRef",
    "OptionSettings",
    "Quote",
    "QuoteContext",
    "QuoteItem",
    "QuoteLine",
    "QuoteState",
    "SettingsSnapshot",
    "ShippingInfo",
    "VariantInfo",
    "coupon_share",
    "quote",
    "shipping_fee_for",
    "unit_values",
    "units_value",
]
