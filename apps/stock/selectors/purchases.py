"""Purchases list and detail, the product finder and owner hints (F3, F4).

Public functions select no cost column. `*_with_cost` functions are called only for a viewer
who passed `rules.can_see_purchase_costs` (owner, or the author inside the 24 h window).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from django.db.models import Count, DecimalField, Exists, F, Max, OuterRef, Q, QuerySet, Sum
from django.db.models.functions import Coalesce

from apps.audit.models import ActivityLog
from apps.catalogue.models import Variant

from ..models import MovementKind, Purchase, PurchaseLine, StockLot, StockMovement, Supplier
from . import LABEL_COLUMNS, Rows, person_name, thumb_subquery

_MONEY = DecimalField(max_digits=14, decimal_places=2)
# Lines that count: the live ones, or (on a voided purchase) the ones the void itself took out,
# stamped with the header's `voided_at`. Lines removed by an earlier edit stay out of the size.
LIVE_LINES = Q(lines__voided_at__isnull=True) | Q(lines__voided_at=F("voided_at"))

_HEADER = (
    "id",
    "date",
    "supplier_id",
    "invoice_ref",
    "rates_include_vat",
    "created_by_id",
    "created_at",
    "updated_at",
    "voided_at",
)


def _names() -> dict[str, Any]:
    return {
        "supplier_name": F("supplier__name"),
        "author": person_name("created_by"),
    }


def purchase_list(
    *, q: str = "", supplier_id: int | None = None, author_id: int | None = None
) -> Rows:
    """Rows (dicts), newest first, with line and unit counts; no money. `q` matches the supplier
    name, invoice reference, product name and SKU only."""
    qs = Purchase.objects.all()
    term = q.strip()
    if term:
        lines = PurchaseLine.objects.filter(purchase_id=OuterRef("pk")).filter(
            Q(variant__sku__icontains=term)
            | Q(variant__product__name_it__icontains=term)
            | Q(variant__product__name_en__icontains=term)
        )
        qs = qs.filter(
            Q(supplier__name__icontains=term) | Q(invoice_ref__icontains=term) | Exists(lines)
        )
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    if author_id:
        qs = qs.filter(created_by_id=author_id)
    return (
        qs.values(*_HEADER, **_names())
        .annotate(
            line_count=Count("lines", filter=LIVE_LINES),
            units=Coalesce(Sum("lines__qty", filter=LIVE_LINES), 0),
        )
        .order_by("-date", "-id")
    )


def totals_with_cost(purchase_ids: Iterable[int]) -> dict[int, Decimal]:
    """Purchase totals, one aggregate query. Call it only with ids the viewer may see (D3)."""
    rows = (
        Purchase.objects.filter(pk__in=list(purchase_ids))
        .values("pk")
        .annotate(
            total=Sum(
                F("lines__qty") * F("lines__unit_cost"), filter=LIVE_LINES, output_field=_MONEY
            )
        )
        .order_by()
    )
    return {r["pk"]: r["total"] or Decimal("0.00") for r in rows}


def purchase_detail(purchase_id: int) -> dict[str, Any] | None:
    """Header of one purchase, no money."""
    return (
        Purchase.objects.filter(pk=purchase_id)
        .values(
            *_HEADER,
            "note",
            "void_reason",
            supplier_phone=F("supplier__phone"),
            voided_by_name=person_name("voided_by"),
            **_names(),
        )
        .first()
    )


LABEL_COLUMNS_VARIANT = {k: F(f"variant__{v.name!s}") for k, v in LABEL_COLUMNS.items()}


def _lines(purchase_id: int, *cols: str, **named: Any) -> Rows:
    return (
        PurchaseLine.objects.filter(purchase_id=purchase_id)
        .order_by("position", "id")
        .values(
            "id",
            "variant_id",
            "position",
            "qty",
            "voided_at",
            *cols,
            sku=F("variant__sku"),
            product_id=F("variant__product_id"),
            name_it=F("variant__product__name_it"),
            name_en=F("variant__product__name_en"),
            used_qty=Coalesce(F("lot__qty_in") - F("lot__qty_left"), 0),
            **LABEL_COLUMNS_VARIANT,
            **named,
        )
    )


def lines_public(purchase_id: int) -> Rows:
    """Lines (dicts) with `used_qty` (units of the lot already gone), no money."""
    return _lines(purchase_id)


def lines_with_cost(purchase_id: int) -> Rows:
    """Lines with unit_cost and line_total. Viewer must pass can_see_purchase_costs."""
    return _lines(
        purchase_id,
        "unit_cost",
        line_total=F("qty") * F("unit_cost"),
    )


def used_line_ids(purchase_id: int) -> set[int]:
    """Live lines whose lot is used (units gone, or a movement beyond the purchase's own): they
    cannot be removed and the date is frozen. For the edit form."""
    gone = set(
        StockLot.objects.filter(
            purchase_line__purchase_id=purchase_id,
            purchase_line__voided_at__isnull=True,
            qty_left__lt=F("qty_in"),
        ).values_list("purchase_line_id", flat=True)
    )
    other = set(
        StockMovement.objects.filter(
            lot__purchase_line__purchase_id=purchase_id,
            lot__purchase_line__voided_at__isnull=True,
        )
        .exclude(kind__in=(MovementKind.PURCHASE_IN, MovementKind.PURCHASE_FIX))
        .values_list("lot__purchase_line_id", flat=True)
    )
    return {i for i in gone | other if i is not None}


def history(purchase_id: int) -> Rows:
    """Owner only: the log rows of this purchase, oldest first."""
    return (
        ActivityLog.objects.filter(object_type="stock.purchase", object_id=str(purchase_id))
        .order_by("at", "id")
        .values("id", "action", "at", "data", actor_name=person_name("actor"))
    )


# ---- the product finder -------------------------------------------------------------------------


def _variant_rows(qs: QuerySet[Variant]) -> Rows:
    sibling_count = Variant.objects.filter(product_id=OuterRef("product_id")).values("product_id")
    return qs.values(
        "sku",
        "product_id",
        "active",
        variant_id=F("pk"),
        name_it=F("product__name_it"),
        name_en=F("product__name_en"),
        product_active=F("product__active"),
        thumb=thumb_subquery(),
        variants_in_product=sibling_count.annotate(n=Count("pk")).values("n"),
        **LABEL_COLUMNS,
    )


def find_variants(q: str, limit: int = 20) -> Rows:
    """Variants whose product name or SKU contains `q` (2+ letters), at most `limit`. Rows carry
    `variants_in_product`, so the sheet can show one button or a set of chips."""
    term = q.strip()
    if len(term) < 2:
        return Variant.objects.none()
    qs = Variant.objects.filter(
        Q(product__name_it__icontains=term)
        | Q(product__name_en__icontains=term)
        | Q(sku__icontains=term)
    ).order_by("product__name_it", "product_id", "pk")
    return _variant_rows(qs)[: max(limit, 0)]


def variants_by_ids(variant_ids: Iterable[int]) -> Rows:
    """The finder rows (no cost) for known variant ids, in name order: the purchase form uses it
    to show the lines it re-renders."""
    qs = Variant.objects.filter(pk__in=list(variant_ids)).order_by("product__name_it", "pk")
    return _variant_rows(qs)


def recent_variants(user: object, limit: int = 8) -> Rows:
    """The variants this user bought most recently (live lines of live purchases)."""
    user_id = getattr(user, "pk", None)
    if user_id is None:
        return Variant.objects.none()
    qs = (
        Variant.objects.filter(
            purchase_lines__purchase__created_by_id=user_id,
            purchase_lines__purchase__voided_at__isnull=True,
            purchase_lines__voided_at__isnull=True,
        )
        .annotate(last_bought=Max("purchase_lines__purchase__created_at"))
        .order_by("-last_bought", "pk")
    )
    return _variant_rows(qs)[: max(limit, 0)]


def last_supplier_for(user: object) -> dict[str, Any] | None:
    """Supplier of the user's latest live purchase, when still active: {id, name}."""
    user_id = getattr(user, "pk", None)
    if user_id is None:
        return None
    row = (
        Purchase.objects.filter(
            created_by_id=user_id, voided_at__isnull=True, supplier__active=True
        )
        .order_by("-created_at", "-id")
        .values("supplier_id", supplier_name=F("supplier__name"))
        .first()
    )
    return {"id": row["supplier_id"], "name": row["supplier_name"]} if row else None


@dataclass(frozen=True)
class LastCost:
    unit_cost: Decimal
    cost_includes_vat: bool
    received_on: date


def last_unit_cost(variant_id: int, *, includes_vat: bool | None = None) -> LastCost | None:
    """Owner only: the cost of the latest non-voided purchase lot of the variant. With
    `includes_vat` only lots in that IVA mode count (costs of both modes are never mixed)."""
    lots = StockLot.objects.filter(variant_id=variant_id, source="purchase", voided_at__isnull=True)
    if includes_vat is not None:
        lots = lots.filter(cost_includes_vat=includes_vat)
    row = (
        lots.order_by("-received_on", "-id")
        .values("unit_cost", "cost_includes_vat", "received_on")
        .first()
    )
    return LastCost(**row) if row else None


def supplier_choices() -> Rows:
    """Active suppliers for the purchase form combo: {id, name}."""
    return Supplier.objects.filter(active=True).order_by("name", "id").values("id", "name")


def supplier_choices_keeping(keep: int | None) -> list[dict[str, Any]]:
    """Active suppliers, plus `keep` when it is an inactive supplier that has purchases (an edit
    page keeps the purchase's own supplier selectable; an unrelated id adds nothing)."""
    choices = list(supplier_choices())
    if keep and all(c["id"] != keep for c in choices):
        row = Supplier.objects.filter(pk=keep, purchases__isnull=False).values("id", "name").first()
        if row:
            choices.append(row)
    return choices
