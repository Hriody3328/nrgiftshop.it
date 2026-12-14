"""What the catalogue asks of orders, registered in `OrdersConfig.ready()` (catalogue never
imports orders)."""

from collections.abc import Sequence

from .models import OrderLine


def variants_on_orders(variant_ids: Sequence[int]) -> list[str]:
    """Delete blocker (V30): a variant on any order line cannot go. A plain EXISTS: no
    `select_for_update`, because locking Order after `lock_stock` would invert the lock order
    (the PROTECT foreign key is the final guard)."""
    ids = list(variant_ids)
    if ids and OrderLine.objects.filter(variant_id__in=ids).exists():
        return ["It is on an order; deactivate it instead."]
    return []
