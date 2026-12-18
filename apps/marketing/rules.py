"""The coupon rules, pure (plan-011 K2-K8, K10-K12). No database, no clock: `now` comes from the
quote context, the numbers from `CouponFacts`.

Error keys (message keys, see `messages.py`), in the order they win ("Error precedence"):
invalid, expired, used_up, already_used, minimum, offer_only, not_applicable, nothing_to_waive.
Notes (applied with a remark): "pending", "shipping_no_longer_free", "missing:<amount>" (with
`minimum`).
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from apps.core.money import quantize_money
from apps.orders.pricing import (
    CENT,
    ZERO,
    QuoteContext,
    QuoteLine,
    coupon_share,
    shipping_fee_for,
)

from .facts import CouponFacts
from .models import AppliesTo, CouponKind, CouponStatus

INVALID = "invalid"
EXPIRED = "expired"
USED_UP = "used_up"
ALREADY_USED = "already_used"
MINIMUM = "minimum"
OFFER_ONLY = "offer_only"
NOT_APPLICABLE = "not_applicable"
NOTHING_TO_WAIVE = "nothing_to_waive"

NOTE_PENDING = "pending"
NOTE_SHIPPING_NO_LONGER_FREE = "shipping_no_longer_free"
NOTE_MISSING_PREFIX = "missing:"


@dataclass(frozen=True)
class CouponOutcome:
    error: str | None = None
    discount: Decimal = ZERO
    shares: tuple[Decimal, ...] = ()  # one per quote line, 0 on ineligible lines (K7)
    shipping_waived: Decimal = ZERO  # K8 / R3
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def applied(self) -> bool:
        return self.error is None


def _fail(key: str, *notes: str) -> CouponOutcome:
    return CouponOutcome(error=key, notes=tuple(notes))


def gate_error(facts: CouponFacts, now: datetime, *, final: bool = False) -> str | None:
    """Steps 1-4 of the precedence: usable window, personal match, total and per-customer uses.
    `final=False` (a quote): an unknown identity skips the personal and per-customer checks
    (pending, K12). `final=True` (reserve under lock): the personal match is always required,
    the per-customer count is checked whenever an identity exists."""
    if facts.status != CouponStatus.ACTIVE or now < facts.starts_at:
        return INVALID
    decided = final or facts.identity_known
    if facts.personal and decided and not facts.recipient_match:
        return INVALID
    if facts.ends_at is not None and now >= facts.ends_at:
        return EXPIRED
    if facts.max_uses is not None and facts.uses_total >= facts.max_uses:
        return USED_UP
    if (
        facts.max_uses_per_customer is not None
        and facts.identity_known
        and facts.uses_mine >= facts.max_uses_per_customer
    ):
        return ALREADY_USED
    return None


def _in_scope(facts: CouponFacts, product_id: int, category_id: int) -> bool:
    if facts.applies_to == AppliesTo.ALL:
        return True
    if facts.applies_to == AppliesTo.CATEGORIES:
        return category_id in facts.include_categories
    if facts.applies_to == AppliesTo.PRODUCTS:
        return product_id in facts.include_products
    return False  # an unknown scope matches nothing


def _excluded(facts: CouponFacts, product_id: int, category_id: int) -> bool:
    return product_id in facts.exclude_products or category_id in facts.exclude_categories


def _eligibility(
    facts: CouponFacts, lines: tuple[QuoteLine, ...], ctx: QuoteContext
) -> tuple[list[bool], bool]:
    """(eligible flags per line, whether some in-scope line was skipped only for being on offer)."""
    flags: list[bool] = []
    offer_blocked = False
    for ln in lines:
        info = ctx.variants.get(ln.variant_id)
        if ln.error is not None or info is None:
            flags.append(False)
            continue
        if not _in_scope(facts, info.product_id, info.category_id) or _excluded(
            facts, info.product_id, info.category_id
        ):
            flags.append(False)
            continue
        if ln.on_offer:
            offer_blocked = True
            flags.append(False)
            continue
        flags.append(True)
    return flags, offer_blocked


def raw_discount(facts: CouponFacts, eligible_total: Decimal) -> Decimal:
    """K6 before the cart cap: percent (rounded half up, capped) or amount (at most E)."""
    if facts.kind == CouponKind.PERCENT:
        d = (eligible_total * facts.value / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if facts.max_discount is not None:
            d = min(d, facts.max_discount)
        return d
    if facts.kind == CouponKind.AMOUNT:
        return min(facts.value, eligible_total)
    return ZERO


def evaluate(
    facts: CouponFacts | None,
    lines: tuple[QuoteLine, ...],
    subtotal: Decimal,
    ctx: QuoteContext,
) -> CouponOutcome:
    """Judge a coupon for a priced cart. `lines` are the quote lines after the offer provider
    (`on_offer` set). The first failing step wins; see the module docstring."""
    if facts is None:
        return _fail(INVALID)
    err = gate_error(facts, ctx.now)
    if err:
        return _fail(err)
    if facts.min_subtotal is not None and subtotal < facts.min_subtotal:
        return _fail(
            MINIMUM, NOTE_MISSING_PREFIX + str(quantize_money(facts.min_subtotal - subtotal))
        )
    notes: list[str] = []
    if facts.kind == CouponKind.FREE_SHIPPING:  # scope does not matter for shipping (K8)
        fee = shipping_fee_for(ctx, subtotal)
        if fee <= 0:
            return _fail(NOTHING_TO_WAIVE)
        notes.extend(_pending(facts))
        return CouponOutcome(
            shares=tuple(ZERO for _ in lines), shipping_waived=fee, notes=tuple(notes)
        )
    flags, offer_blocked = _eligibility(facts, lines, ctx)
    eligible_total = sum((ln.line_total for ln, ok in zip(lines, flags, strict=True) if ok), ZERO)
    if not any(flags):
        return _fail(OFFER_ONLY if offer_blocked else NOT_APPLICABLE)
    discount = min(raw_discount(facts, eligible_total), max(subtotal - CENT, ZERO))
    discount = quantize_money(discount)
    if discount <= 0:
        return _fail(NOT_APPLICABLE)  # R15
    parts = coupon_share(
        discount, [ln.line_total if ok else ZERO for ln, ok in zip(lines, flags, strict=True)]
    )
    notes.extend(_pending(facts))
    if (
        shipping_fee_for(ctx, subtotal) <= 0 < shipping_fee_for(ctx, subtotal - discount)
    ):  # R4: the coupon pulls the cart under the free-shipping threshold
        notes.append(NOTE_SHIPPING_NO_LONGER_FREE)
    return CouponOutcome(discount=discount, shares=tuple(parts), notes=tuple(notes))


def _pending(facts: CouponFacts) -> list[str]:
    limited = facts.personal or facts.max_uses_per_customer is not None
    return [NOTE_PENDING] if limited and not facts.identity_known else []
