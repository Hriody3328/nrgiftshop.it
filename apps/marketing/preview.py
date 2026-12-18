"""Live preview of a coupon form for the portal (plan-011 K28). Writes nothing and reads only
the settings: it prices a one-line sample cart with the coupon the owner is typing and returns
the same `CouponLine` the storefront shows (render it with `marketing/_coupon_line.html`)."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.orders.pricing import (
    Quote,
    QuoteContext,
    QuoteItem,
    ShippingInfo,
    VariantInfo,
    quote,
)
from apps.orders.pricing_providers import BaseProvider, ShippingProvider
from apps.orders.selectors import settings_snapshot
from apps.shop import selectors as shop_selectors

from .facts import CouponFacts
from .models import AppliesTo
from .presenter import CouponLine, build_line
from .provider import CouponProvider
from .services.coupons import CouponInput, clean

SAMPLE_VARIANT = 1
SAMPLE_REF = (
    0  # sample product / category id: no real row, so an exclude of a real id never hits it
)


@dataclass(frozen=True)
class Preview:
    errors: dict[str, list[str]] = field(default_factory=dict)  # form errors; no line then
    quote: Quote | None = None
    it: CouponLine | None = None
    en: CouponLine | None = None


def preview(
    data: CouponInput, *, sample_subtotal: Decimal = Decimal("60.00"), now: datetime | None = None
) -> Preview:
    """Price `sample_subtotal` (one item) with the coupon in `data`; both languages."""
    from .errors import ValidationFailed

    now = now or timezone.now()
    try:
        cleaned = clean(data, now=now)
    except ValidationFailed as exc:
        return Preview(errors=exc.errors)
    s = cleaned.scalars
    t = cleaned.targets
    # The sample item sits in scope when the coupon targets something, and outside the excludes.
    product_id = t["include_products"][0] if t["include_products"] else SAMPLE_REF
    category_id = t["include_categories"][0] if t["include_categories"] else SAMPLE_REF
    if s["applies_to"] == AppliesTo.ALL:
        product_id, category_id = SAMPLE_REF, SAMPLE_REF
    facts = CouponFacts(
        coupon_id=0,
        code=s["code"] or "CODE",
        status=s["status"],
        kind=s["kind"],
        value=s["value"],
        max_discount=s["max_discount"],
        starts_at=s["starts_at"],
        ends_at=s["ends_at"],
        min_subtotal=s["min_subtotal"],
        applies_to=s["applies_to"],
        max_uses=s["max_uses"],
        max_uses_per_customer=s["max_uses_per_customer"],
        personal=s["personal"],
        text_it=s["text_it"],
        text_en=s["text_en"],
        stamp="preview",
        include_categories=frozenset(t["include_categories"]),
        include_products=frozenset(t["include_products"]),
        exclude_categories=frozenset(t["exclude_categories"]),
        exclude_products=frozenset(t["exclude_products"]),
        identity_known=True,
        recipient_match=True,
    )
    ctx = QuoteContext(
        variants={
            SAMPLE_VARIANT: VariantInfo(
                variant_id=SAMPLE_VARIANT,
                price=sample_subtotal,
                compare_at_price=None,
                variant_active=True,
                product_active=True,
                category_active=True,
                available=10**6,
                product_id=product_id,
                category_id=category_id,
            )
        },
        settings=settings_snapshot(),
        methods={
            m.code: ShippingInfo(m.code, m.fee, m.active, m.cutoff_time)
            for m in shop_selectors.shipping_methods()
        },
        delivery_method="standard",
        cap="",
        payment_option="A",
        now=now,
        coupon_code=facts.code,
        facts={"coupon": facts},
    )
    q = quote(
        (QuoteItem(SAMPLE_VARIANT, 1),),
        ctx,
        providers=(BaseProvider(), CouponProvider(), ShippingProvider()),
    )
    kwargs: dict[str, Any] = {
        "typed_code": facts.code,
        "text_it": facts.text_it,
        "text_en": facts.text_en,
        "kind": facts.kind,
        "value": facts.value,
        "max_discount": facts.max_discount,
    }
    return Preview(
        quote=q, it=build_line(q, lang="it", **kwargs), en=build_line(q, lang="en", **kwargs)
    )
