"""What the catalogue asks of stock, registered in `StockConfig.ready()` (catalogue never
imports stock)."""

from collections.abc import Sequence

from django.db import transaction
from django.db.models import Q

from apps.catalogue.models import Variant

from .models import DamagedLot, PurchaseLine, StockLot, StockMovement, VariantStock
from .services.locks import lock_stock


def on_variant_created(variant: Variant) -> None:
    """Every variant gets its (zero) counter row. Idempotent."""
    with transaction.atomic():
        VariantStock.objects.get_or_create(variant_id=variant.pk)


def variants_in_use(variant_ids: Sequence[int]) -> list[str]:
    """Delete blocker (I8): a variant with stock history (lot, damaged lot, movement or purchase
    line) cannot go. Locks the stock rows first, so a parallel purchase cannot slip in."""
    ids = list(variant_ids)
    if not ids:
        return []
    with transaction.atomic():
        lock_stock(ids)
        in_ids = Q(variant_id__in=ids)
        used = (
            StockLot.objects.filter(in_ids).exists()
            or DamagedLot.objects.filter(in_ids).exists()
            or StockMovement.objects.filter(in_ids).exists()
            or PurchaseLine.objects.filter(in_ids).exists()
        )
    if used:
        return ["It has stock history (purchases or movements); deactivate it instead."]
    return []
