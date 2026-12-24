"""Offer facts (plan-010 OF12): what `OfferProvider.quote` needs, read once per quote.

`load_offer_facts` is the `always` facts loader of the `offer` slot: ONE query for the active
offer lines of the quote's variants (none for an empty id list). `active_line_rows` is the shared
query: the storefront selector `offer_prices` reads the same rows.
"""

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from django.db.models import F, QuerySet

from .offer_models import OfferLine
from .offer_rules import OfferFact

__all__ = ["OfferFact", "active_lines", "load_offer_facts"]


def active_lines(variant_ids: Iterable[int], now: datetime) -> QuerySet[OfferLine]:
    """The offer lines of these variants whose window holds `now` and that have qty left."""
    return OfferLine.objects.filter(
        variant_id__in=list(variant_ids),
        starts_at__lte=now,
        ends_at__gt=now,
        offer_qty__gt=F("reserved_qty") + F("sold_qty"),
    )


def load_offer_facts(*, variant_ids: Iterable[int], now: datetime) -> dict[int, OfferFact]:
    """The registered `always` loader: `{variant_id: OfferFact}`, one query. The overlap
    constraint keeps it to at most one active line per variant."""
    ids = tuple(variant_ids)
    if not ids:
        return {}
    rows: Any = active_lines(ids, now).values_list(
        "variant_id",
        "pk",
        "offer_id",
        "discount_type",
        "value",
        "offer_qty",
        "reserved_qty",
        "sold_qty",
        "offer__max_qty_per_order",
        "updated_at",
        "starts_at",
        "ends_at",
    )
    return {
        variant_id: OfferFact(
            variant_id=variant_id,
            offer_line_id=line_id,
            offer_id=offer_id,
            discount_type=discount_type,
            value=value,
            left=offer_qty - reserved - sold,
            max_per_order=max_per_order,
            stamp=updated_at.isoformat(),
            starts_at=starts_at,
            ends_at=ends_at,
        )
        for (
            variant_id, line_id, offer_id, discount_type, value, offer_qty, reserved, sold,
            max_per_order, updated_at, starts_at, ends_at,
        ) in rows
    }  # fmt: skip
