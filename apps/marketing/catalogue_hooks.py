"""What the catalogue asks of marketing, registered in `MarketingConfig.ready()` (D21)."""

from collections.abc import Sequence

from django.db.models import Q
from django.utils import timezone

from apps.catalogue.models import Variant

from .models import CouponTarget


def variants_on_live_coupons(variant_ids: Sequence[int]) -> list[str]:
    """Delete blocker: deleting a variant cascades from its product, never from a coupon target,
    but removing EVERY variant of a targeted product would silently shrink a running coupon's
    scope. Block while a coupon that has not ended targets (include or exclude) a product whose
    variants would all be gone; deleting some variants of a multi-variant product is fine."""
    ids = set(variant_ids)
    if not ids:
        return []
    live = Q(coupon__ends_at__isnull=True) | Q(coupon__ends_at__gt=timezone.now())
    targeted = set(
        CouponTarget.objects.filter(live, product__variants__in=ids).values_list(
            "product_id", flat=True
        )
    )
    for product_id in targeted:
        remaining = Variant.objects.filter(product_id=product_id).exclude(pk__in=ids)
        if not remaining.exists():
            return ["A coupon that has not ended targets this product; end the coupon first."]
    return []
