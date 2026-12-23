"""Adjustment history and damaged stock lists (F8, F9).

- `adjustment_list()` is OWNER ONLY (rows carry the free-text note).
- `damaged_list()` is public: quantities only, no cost, no note, no model instances.
- `damaged_list_with_cost()` and `at_risk_total()` are OWNER ONLY (cost at risk).
"""

from decimal import Decimal

from django.db.models import DecimalField, F, Max, Q, Sum
from django.db.models.functions import Coalesce

from ..models import DamagedLot, MovementKind, StockMovement
from . import LABEL_COLUMNS, Rows, person_name

_MONEY = DecimalField(max_digits=14, decimal_places=2)
# Old "return to supplier" adjustments (a credit, taken from a lot) still read as adjustments; the
# plan-021 purchase-return movements (no credit) never do.
_ADJUSTMENT = Q(kind__in=[MovementKind.ADJUST_IN, MovementKind.ADJUST_OUT]) | Q(
    kind=MovementKind.SUPPLIER_RETURN, lot__isnull=False, supplier_credit__isnull=False
)


def adjustment_list() -> Rows:
    """OWNER ONLY. One dict per adjustment (movements grouped by batch), newest first: variant,
    kind, reason, note, who, signed `qty`, `last_at` and the variant's stock now (`on_hand_now`)."""
    return (
        StockMovement.objects.filter(_ADJUSTMENT)
        .order_by()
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
            user_name=person_name("user"),
            **_labels(),
        )
        .annotate(qty=Sum("on_hand_delta"), last_at=Max("at"))
        .order_by("-last_at", "-qty")
    )


def _labels() -> dict[str, F]:
    """Variant option labels reached from a movement (LABEL_COLUMNS are relative to Variant)."""
    return {k: F(f"variant__{v.name}") for k, v in LABEL_COLUMNS.items()}


def _damaged(*extra: str, **annotations: object) -> Rows:
    return (
        DamagedLot.objects.filter(qty_left__gt=0)
        .order_by("-created_at", "-id")
        .values(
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
            **_labels(),
            **annotations,
        )
    )


def damaged_list() -> Rows:
    """Open damaged lots (units left), newest first. No cost, no note."""
    return _damaged()


def damaged_list_with_cost() -> Rows:
    """OWNER ONLY: the same rows plus unit_cost, its IVA mode and `at_risk` = qty_left x cost."""
    return _damaged(
        "unit_cost",
        "cost_includes_vat",
        at_risk=F("qty_left") * F("unit_cost"),
    )


def at_risk_total() -> Decimal:
    """OWNER ONLY: cost of every damaged unit still in the damaged lots."""
    total = DamagedLot.objects.filter(qty_left__gt=0).aggregate(
        v=Coalesce(Sum(F("qty_left") * F("unit_cost"), output_field=_MONEY), Decimal("0.00"))
    )["v"]
    return Decimal(total)
