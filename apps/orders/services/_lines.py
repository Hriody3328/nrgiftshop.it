"""Build the frozen OrderLine rows from a quote (snapshots of names, labels, SKU, prices)."""

from collections.abc import Sequence
from decimal import Decimal

from apps.catalogue.models import Variant

from ..models import Order, OrderLine
from ..pricing import QuoteLine


def _label(variant: Variant, lang: str) -> str:
    values = [v for v in (variant.value1, variant.value2) if v is not None]
    if lang == "en":
        return " / ".join((v.value_en or v.value_it) for v in values)
    return " / ".join(v.value_it for v in values)


def create_lines(order: Order, qlines: Sequence[QuoteLine]) -> list[OrderLine]:
    """One OrderLine per quote line, in quote order, with the line's `coupon_share` computed by
    `quote()` (largest remainder over the eligible lines). Σ shares must equal the order's
    `coupon_discount`: a mismatch is a bug and nothing is written."""
    if sum((ql.coupon_share for ql in qlines), Decimal("0.00")) != order.coupon_discount:
        raise ValueError("the line coupon shares do not add up to the order discount")
    variants = {
        v.pk: v
        for v in Variant.objects.filter(pk__in=[ln.variant_id for ln in qlines]).select_related(
            "product", "value1", "value2"
        )
    }
    rows = []
    for position, ql in enumerate(qlines):
        variant = variants[ql.variant_id]
        rows.append(
            OrderLine(
                order=order,
                variant=variant,
                position=position,
                product_name_it=variant.product.name_it,
                product_name_en=variant.product.name_en,
                variant_label_it=_label(variant, "it"),
                variant_label_en=_label(variant, "en"),
                sku=variant.sku,
                qty=ql.qty,
                list_price=ql.list_price,
                unit_price=ql.unit_price,
                coupon_share=ql.coupon_share,
                gift_note=ql.gift_note[:200],
                gift_wrap=ql.gift_wrap,
            )
        )
    return OrderLine.objects.bulk_create(rows)
