"""Coupon facts (plan-011 Approach, R6): everything `rules.evaluate` needs, read once per quote.

`load_coupon_facts` is the facts loader registered for the `coupon` slot. It reads the Coupon row
FIRST; a blank or K1-invalid code returns None with 0 queries. At most 4 queries: coupon,
targets, recipient match (personal only), use counts (limited coupons only). The result is a
frozen value: `quote()` stays pure.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.db.models import Count, Q

from apps.orders.pricing import CustomerRef

from .identity import hashes_of, keys_of, normalize_code
from .models import (
    LIVE_STATES,
    Coupon,
    CouponRecipient,
    CouponTarget,
    CouponUse,
    TargetMode,
)

_EMPTY: frozenset[int] = frozenset()


@dataclass(frozen=True)
class CouponFacts:
    coupon_id: int
    code: str
    status: str
    kind: str
    value: Decimal
    max_discount: Decimal | None
    starts_at: datetime
    ends_at: datetime | None
    min_subtotal: Decimal | None
    applies_to: str
    max_uses: int | None
    max_uses_per_customer: int | None
    personal: bool
    text_it: str
    text_en: str
    stamp: str  # `updated_at.isoformat()`: the fingerprint and `reserve` compare it
    include_categories: frozenset[int] = _EMPTY
    include_products: frozenset[int] = _EMPTY
    exclude_categories: frozenset[int] = _EMPTY
    exclude_products: frozenset[int] = _EMPTY
    identity_known: bool = False  # False: per-customer and personal checks are `pending` (K12)
    recipient_match: bool = False
    uses_total: int = 0
    uses_mine: int = 0


def identity_known(customer: CustomerRef | None) -> bool:
    """None: nobody asked yet (pending, K12). Any `CustomerRef`, even an empty one, means the
    identity is final: an empty ref is a counter sale with no linked customer (K20), "nobody"."""
    return customer is not None


def build_facts(
    coupon: Coupon, customer: CustomerRef | None, *, with_targets: bool = True
) -> CouponFacts:
    """Facts of a coupon row for one identity (queries: targets, recipients, counts)."""
    known = identity_known(customer)
    inc_cat: set[int] = set()
    inc_prod: set[int] = set()
    exc_cat: set[int] = set()
    exc_prod: set[int] = set()
    if with_targets:
        for mode, category_id, product_id in CouponTarget.objects.filter(
            coupon_id=coupon.pk
        ).values_list("mode", "category_id", "product_id"):
            cats, prods = (inc_cat, inc_prod) if mode == TargetMode.INCLUDE else (exc_cat, exc_prod)
            if category_id is not None:
                cats.add(category_id)
            if product_id is not None:
                prods.add(product_id)
    match = False
    if coupon.personal and known and customer is not None:
        who = Q(email_key__in=keys_of(customer))
        if customer.user_id is not None:
            who |= Q(user_id=customer.user_id)
        match = CouponRecipient.objects.filter(who, coupon_id=coupon.pk).exists()
    total = mine = 0
    needs_counts = coupon.max_uses is not None or (
        coupon.max_uses_per_customer is not None and known
    )
    if needs_counts:
        who_used = Q(pk__in=[])
        if known and customer is not None:
            who_used = Q(email_hash__in=hashes_of(customer) or ["-"])
            if customer.user_id is not None:
                who_used |= Q(user_id=customer.user_id)
        counts = CouponUse.objects.filter(coupon_id=coupon.pk, state__in=LIVE_STATES).aggregate(
            total=Count("pk"), mine=Count("pk", filter=who_used)
        )
        total, mine = counts["total"], counts["mine"]
    return CouponFacts(
        coupon_id=coupon.pk,
        code=coupon.code,
        status=coupon.status,
        kind=coupon.kind,
        value=coupon.value,
        max_discount=coupon.max_discount,
        starts_at=coupon.starts_at,
        ends_at=coupon.ends_at,
        min_subtotal=coupon.min_subtotal,
        applies_to=coupon.applies_to,
        max_uses=coupon.max_uses,
        max_uses_per_customer=coupon.max_uses_per_customer,
        personal=coupon.personal,
        text_it=coupon.text_it,
        text_en=coupon.text_en,
        stamp=coupon.updated_at.isoformat(),
        include_categories=frozenset(inc_cat),
        include_products=frozenset(inc_prod),
        exclude_categories=frozenset(exc_cat),
        exclude_products=frozenset(exc_prod),
        identity_known=known,
        recipient_match=match,
        uses_total=total,
        uses_mine=mine,
    )


def load_coupon_facts(
    *, coupon_code: str, customer: CustomerRef | None, now: datetime
) -> CouponFacts | None:
    """The registered facts loader. None (no query at all) for a code failing K1; None after one
    query for an unknown code. `now` is unused here: windows are judged by the provider."""
    code = normalize_code(coupon_code)
    if code is None:
        return None
    coupon = Coupon.objects.filter(code=code).first()
    if coupon is None:
        return None
    return build_facts(coupon, customer)
