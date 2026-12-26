"""Adjustment history and damaged stock lists (F8, F9).

- `adjustment_list()` is OWNER ONLY (rows carry the free-text note).
- `damaged_list()` and `damaged_counts()` are public: quantities only, no cost, no note, no model
  instances.
- `damaged_list_with_cost()` and `at_risk_total()` are OWNER ONLY (cost at risk).
"""

from datetime import date, datetime, time
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Max, Q, QuerySet, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from ..models import DamagedLot, MovementKind, StockMovement
from . import LABEL_COLUMNS, Rows, person_name, thumb_subquery

_MONEY = DecimalField(max_digits=14, decimal_places=2)
# Old "return to supplier" adjustments (a credit, taken from a lot) still read as adjustments; the
# plan-021 purchase-return movements (no credit) never do.
_ADJUSTMENT = Q(kind__in=[MovementKind.ADJUST_IN, MovementKind.ADJUST_OUT]) | Q(
    kind=MovementKind.SUPPLIER_RETURN, lot__isnull=False, supplier_credit__isnull=False
)


# the adjustment list's filter cards beside "All": units added, units removed, made this month
ADJUSTMENT_SHOWS = ("added", "removed", "month")


def _month_start(today: date) -> datetime:
    return timezone.make_aware(datetime.combine(today.replace(day=1), time.min))


def _adjustments(q: str = "") -> Rows:
    """The adjustments (movements grouped by batch) whose product name or SKU holds `q`."""
    qs = StockMovement.objects.filter(_ADJUSTMENT)
    term = q.strip()
    if term:
        qs = qs.filter(
            Q(variant__sku__icontains=term)
            | Q(variant__product__name_it__icontains=term)
            | Q(variant__product__name_en__icontains=term)
        )
    return (
        qs.order_by()
        .values(
            "batch",
            "kind",
            "reason",
            "note",
            "variant_id",
            on_hand_now=Coalesce(F("variant__stock__on_hand"), 0),
            sku=F("variant__sku"),
            name_it=F("variant__product__name_it"),
            name_en=F("variant__product__name_en"),
            thumb=thumb_subquery("variant__product_id"),
            user_name=person_name("user"),
            **_labels(),
        )
        .annotate(qty=Sum("on_hand_delta"), last_at=Max("at"))
    )


def adjustment_list(q: str = "", show: str = "", today: date | None = None) -> Rows:
    """OWNER ONLY. One dict per adjustment (movements grouped by batch), newest first: variant,
    kind, reason, note, who, signed `qty`, `last_at`, the product's first `thumb` and the
    variant's stock now (`on_hand_now`). `q` matches the product name or SKU; `show` keeps
    `added` (qty > 0), `removed` (qty < 0) or `month` (made in `today`'s month)."""
    rows = _adjustments(q)
    if show == "added":
        rows = rows.filter(qty__gt=0)
    elif show == "removed":
        rows = rows.filter(qty__lt=0)
    elif show == "month" and today is not None:
        rows = rows.filter(last_at__gte=_month_start(today))
    return rows.order_by("-last_at", "-qty")


def adjustment_counts(q: str = "", *, today: date) -> dict[str, int]:
    """OWNER ONLY. How many adjustments each filter card gives for this search: `all`, `added`,
    `removed`, `month`. One query."""
    totals = _adjustments(q).aggregate(
        all=Count("batch"),
        added=Count("batch", filter=Q(qty__gt=0)),
        removed=Count("batch", filter=Q(qty__lt=0)),
        month=Count("batch", filter=Q(last_at__gte=_month_start(today))),
    )
    return {key: int(value or 0) for key, value in totals.items()}


def _labels() -> dict[str, F]:
    """Variant option labels reached from a movement (LABEL_COLUMNS are relative to Variant)."""
    return {k: F(f"variant__{v.name}") for k, v in LABEL_COLUMNS.items()}


# the damaged list's filter cards beside "All" (DamagedLot.source)
DAMAGED_SOURCES = ("stock", "return")


def _open_damaged(q: str = "") -> QuerySet[DamagedLot]:
    """Damaged lots with units left whose product name or SKU holds `q`."""
    qs = DamagedLot.objects.filter(qty_left__gt=0)
    term = q.strip()
    if term:
        qs = qs.filter(
            Q(variant__sku__icontains=term)
            | Q(variant__product__name_it__icontains=term)
            | Q(variant__product__name_en__icontains=term)
        )
    return qs


def _damaged(*extra: str, q: str = "", source: str = "", **annotations: object) -> Rows:
    qs = _open_damaged(q)
    if source in DAMAGED_SOURCES:
        qs = qs.filter(source=source)
    return qs.order_by("-created_at", "-id").values(
        "id",
        "variant_id",
        "source",
        "qty_in",
        "qty_left",
        "created_at",
        *extra,
        sku=F("variant__sku"),
        name_it=F("variant__product__name_it"),
        name_en=F("variant__product__name_en"),
        thumb=thumb_subquery("variant__product_id"),
        **_labels(),
        **annotations,
    )


def damaged_list(q: str = "", source: str = "") -> Rows:
    """Open damaged lots (units left), newest first, with the product's first `thumb`. `q`
    matches the product name or SKU; `source` keeps one source ("stock" / "return"). No cost, no
    note."""
    return _damaged(q=q, source=source)


def damaged_list_with_cost(q: str = "", source: str = "") -> Rows:
    """OWNER ONLY: the same rows plus unit_cost, its IVA mode and `at_risk` = qty_left x cost."""
    return _damaged(
        "unit_cost",
        "cost_includes_vat",
        q=q,
        source=source,
        at_risk=F("qty_left") * F("unit_cost"),
    )


def damaged_counts(q: str = "") -> dict[str, int]:
    """How many open damaged lots each filter card gives for this search (`all`, `stock`,
    `return`) and the damaged units left in all of them (`units`). One query, no cost."""
    totals = _open_damaged(q).aggregate(
        all=Count("pk"),
        units=Coalesce(Sum("qty_left"), 0),
        **{key: Count("pk", filter=Q(source=key)) for key in DAMAGED_SOURCES},
    )
    return {key: int(value or 0) for key, value in totals.items()}


def at_risk_total() -> Decimal:
    """OWNER ONLY: cost of every damaged unit still in the damaged lots."""
    total = DamagedLot.objects.filter(qty_left__gt=0).aggregate(
        v=Coalesce(Sum(F("qty_left") * F("unit_cost"), output_field=_MONEY), Decimal("0.00"))
    )["v"]
    return Decimal(total)
