"""Stock reads for the charts of the portal Home (BRD 05 R7, R10): health and slow movers."""

from datetime import datetime, time, timedelta

from django.db.models import Count, Exists, F, Max, OuterRef, Q, Subquery
from django.utils import timezone

from ..models import MovementKind, StockLot, StockMovement
from . import LABEL_COLUMNS, Rows
from .stock import _annotated

SLOW_DAYS = 60


def stock_health() -> dict[str, int]:
    """Sizes / products on sale that were ever stocked: `ok`, `low`, `out`. Together `low` and
    `out` are the "Low stock" card. One query."""
    low = Q(available_n__gt=0, available_n__lte=F("low_stock_threshold"))
    return (
        _annotated()
        .filter(active=True, product__active=True, ever_stocked=True)
        .aggregate(
            ok=Count("pk", filter=Q(available_n__gt=F("low_stock_threshold"))),
            low=Count("pk", filter=low),
            out=Count("pk", filter=Q(available_n__lte=0)),
        )
    )


def slow_movers(days: int = SLOW_DAYS) -> Rows:
    """Variants with pieces in stock since before the cutoff and not one sold since then, the most
    pieces first. `last_sold` is None when it never sold. One query."""
    day = timezone.localdate() - timedelta(days=days)
    cutoff = timezone.make_aware(datetime.combine(day, time.min))
    sales = StockMovement.objects.filter(variant_id=OuterRef("pk"), kind=MovementKind.SALE_OUT)
    old = StockLot.objects.filter(
        variant_id=OuterRef("pk"), voided_at__isnull=True, qty_left__gt=0, received_on__lt=day
    )
    last = sales.order_by().values("variant_id").annotate(m=Max("at")).values("m")
    return (
        _annotated()
        .filter(Exists(old), ~Exists(sales.filter(at__gte=cutoff)), on_hand_n__gt=0)
        .order_by("-on_hand_n", "pk")
        .values(
            "sku",
            variant_id=F("pk"),
            pieces=F("on_hand_n"),
            last_sold=Subquery(last),
            name_it=F("product__name_it"),
            name_en=F("product__name_en"),
            **LABEL_COLUMNS,
        )
    )
