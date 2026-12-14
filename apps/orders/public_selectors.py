"""Read-only order queries for the public storefront (plan-003): units sold, for ranking."""

from datetime import timedelta

from django.db.models import IntegerField, OuterRef, Subquery, Sum
from django.utils import timezone

from .models import OrderLine, OrderStatus

SOLD_STATUSES = (
    OrderStatus.CONFIRMED,
    OrderStatus.SHIPPED,
    OrderStatus.READY_FOR_PICKUP,
    OrderStatus.DELIVERED,
    OrderStatus.PARTIALLY_RETURNED,
)


def units_sold_subquery(days: int = 90, ref: str = "pk") -> Subquery:
    """Units sold of the outer product (`OuterRef(ref)`) in orders of SOLD_STATUSES created in the
    last `days` days. NULL when nothing sold: the caller wraps it in Coalesce(..., 0)."""
    since = timezone.now() - timedelta(days=days)
    sold = (
        OrderLine.objects.filter(
            variant__product_id=OuterRef(ref),
            order__status__in=SOLD_STATUSES,
            order__created_at__gte=since,
        )
        .order_by()
        .values("variant__product_id")
        .annotate(units=Sum("qty"))
        .values("units")
    )
    return Subquery(sold, output_field=IntegerField())
