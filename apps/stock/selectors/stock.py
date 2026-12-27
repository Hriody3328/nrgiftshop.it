"""Stock list, stock card, lots, movements, low stock (F5, F6, F7, F12).

Public functions select no cost column. `*_with_cost` functions are for the owner only.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from django.db.models import (
    Count,
    DecimalField,
    Exists,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
)
from django.db.models.functions import Coalesce

from apps.accounts.actors import is_owner
from apps.catalogue.models import Product, Variant

from .. import rules
from ..models import StockLot, StockMovement
from . import LABEL_COLUMNS, Rows, person_name, thumb_subquery

_MONEY = DecimalField(max_digits=14, decimal_places=2)
_OWNER_SHOW = {"rate_up"}
_PUBLIC_SHOW = {"low", "out", "never"}
_PUBLIC_SORT = {"name", "available", "-available"}
# The list filter behind each `show` value, shared by the list and its counts (rate_up lives in
# the portal: it needs the owner's rate history).
_SHOW_FILTERS = {
    "low": Q(ever_stocked=True, available_n__gt=0, available_n__lte=F("low_stock_threshold")),
    "out": Q(ever_stocked=True, available_n__lte=0),
    "never": Q(ever_stocked=False),
}


# ---- counters -----------------------------------------------------------------------------------


def available_for(variant_ids: Iterable[int]) -> dict[int, int]:
    """on_hand - reserved per variant (0 for a variant without a counter row)."""
    ids = list(variant_ids)
    rows = (
        Variant.objects.filter(pk__in=ids)
        .annotate(avail=Coalesce(F("stock__on_hand") - F("stock__reserved"), 0))
        .values_list("pk", "avail")
    )
    return {int(pk): int(avail) for pk, avail in rows}


def stock_counts(variant_ids: Iterable[int]) -> dict[int, dict[str, int]]:
    """{variant_id: {on_hand, reserved, available}} in one query (all 0 without a counter row).
    Quantities only, no cost: the product picker of the owner screens shows them per variant."""
    rows = (
        Variant.objects.filter(pk__in=list(variant_ids))
        .annotate(
            on_hand_n=Coalesce(F("stock__on_hand"), 0),
            reserved_n=Coalesce(F("stock__reserved"), 0),
        )
        .values_list("pk", "on_hand_n", "reserved_n")
    )
    return {
        int(pk): {"on_hand": int(on), "reserved": int(res), "available": int(on) - int(res)}
        for pk, on, res in rows
    }


def _ever_stocked(ref: str = "pk") -> Exists:
    return Exists(StockLot.objects.filter(variant_id=OuterRef(ref), voided_at__isnull=True))


def annotate_product_stock(qs: QuerySet[Product]) -> QuerySet[Product]:
    """Add `stock_available` (sum over the active variants, or over all when none is active),
    `stock_low` (an active, ever-stocked variant is at or under its threshold) and `stock_ever`
    (a non-voided lot exists). One correlated subquery each, no extra queries (M7)."""
    avail = F("stock__on_hand") - F("stock__reserved")

    def total(**flt: Any) -> Subquery:
        sub = (
            Variant.objects.filter(product_id=OuterRef("pk"), **flt)
            .order_by()
            .values("product_id")
            .annotate(s=Sum(avail))
            .values("s")
        )
        return Subquery(sub)

    low = Variant.objects.filter(product_id=OuterRef("pk"), active=True).annotate(
        ever=_ever_stocked(), avail=Coalesce(avail, 0)
    )
    return qs.annotate(
        stock_available=Coalesce(total(active=True), total(), 0),
        stock_low=Exists(low.filter(ever=True, avail__lte=F("low_stock_threshold"))),
        stock_ever=Exists(
            StockLot.objects.filter(variant__product_id=OuterRef("pk"), voided_at__isnull=True)
        ),
    )


# ---- stock list ---------------------------------------------------------------------------------


def clean_stock_params(viewer: object, show: str, sort: str) -> tuple[str, str]:
    """Drop the owner-only `show` / `sort` values for anyone else (M4): staff get the default."""
    owner = is_owner(viewer)
    allowed_show = _PUBLIC_SHOW | (_OWNER_SHOW if owner else set())
    allowed_sort = _PUBLIC_SORT | ({"-value"} if owner else set())
    return (show if show in allowed_show else ""), (sort if sort in allowed_sort else "name")


def _annotated() -> Rows:
    """Every variant with its counters (0 without a row) and `ever_stocked`."""
    return Variant.objects.annotate(
        on_hand_n=Coalesce(F("stock__on_hand"), 0),
        reserved_n=Coalesce(F("stock__reserved"), 0),
        damaged_n=Coalesce(F("stock__damaged"), 0),
        ever_stocked=_ever_stocked(),
    ).annotate(available_n=F("on_hand_n") - F("reserved_n"))


def _list_base(q: str, category: int | None, show: str) -> Rows:
    qs = _annotated().filter(Q(active=True) | Q(ever_stocked=True))
    if q.strip():
        term = q.strip()
        qs = qs.filter(
            Q(product__name_it__icontains=term)
            | Q(product__name_en__icontains=term)
            | Q(sku__icontains=term)
        )
    if category:
        qs = qs.filter(product__category_id=category)
    if show in _SHOW_FILTERS:
        qs = qs.filter(_SHOW_FILTERS[show])
    return qs


def stock_show_counts(
    *, q: str = "", category: int | None = None, rate_up_ids: Iterable[int] | None = None
) -> dict[str, int]:
    """How many list rows each `show` value gives for this search and category, in one query.
    Keys: `all`, `low`, `out`, `never`; `rate_up` only when the owner's jump ids are passed (S2)."""
    counts: dict[str, Any] = {"all": Count("pk")}
    counts.update({key: Count("pk", filter=cond) for key, cond in _SHOW_FILTERS.items()})
    ids = None if rate_up_ids is None else list(rate_up_ids)
    if ids:
        counts["rate_up"] = Count("pk", filter=Q(pk__in=ids))
    out = {
        key: int(value or 0)
        for key, value in _list_base(q, category, "").aggregate(**counts).items()
    }
    if ids is not None and not ids:
        out["rate_up"] = 0  # no jumps: skip an empty IN inside the aggregate
    return out


def _list_values(qs: QuerySet[Any], sort: str, *extra: str) -> Rows:
    order = {
        "available": ("available_n", "pk"),
        "-available": ("-available_n", "pk"),
        "-value": ("-value", "pk"),
    }.get(sort, ("product__name_it", "product_id", "pk"))
    return qs.order_by(*order).values(
        "sku",
        "active",
        "product_id",
        "low_stock_threshold",
        "ever_stocked",
        *extra,
        variant_id=F("pk"),
        on_hand=F("on_hand_n"),
        reserved=F("reserved_n"),
        damaged=F("damaged_n"),
        available=F("available_n"),
        name_it=F("product__name_it"),
        name_en=F("product__name_en"),
        category_id=F("product__category_id"),
        thumb=thumb_subquery(),
        **LABEL_COLUMNS,
    )


def stock_list(
    *, q: str = "", category: int | None = None, show: str = "", sort: str = "name"
) -> Rows:
    """One row (dict) per variant, no cost. `sort` is name | available | -available (any other
    value, including the owner's -value, falls back to name: use stock_list_with_cost)."""
    return _list_values(_list_base(q, category, show), sort if sort in _PUBLIC_SORT else "name")


def add_state(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add `state` (never | out | low | ok) from `rules.stock_state`, the one definition."""
    out = []
    for row in rows:
        state = rules.stock_state(row["available"], row["low_stock_threshold"], row["ever_stocked"])
        out.append({**row, "state": state})
    return out


def stock_list_with_cost(
    *, q: str = "", category: int | None = None, show: str = "", sort: str = "name"
) -> Rows:
    """Owner only: the same rows plus `value` (qty_left x unit cost of the lots). Sorting by
    -value is done here in the main query."""
    lots = (
        StockLot.objects.filter(variant_id=OuterRef("pk"), qty_left__gt=0, voided_at__isnull=True)
        .order_by()
        .values("variant_id")
        .annotate(v=Sum(F("qty_left") * F("unit_cost"), output_field=_MONEY))
        .values("v")
    )
    base = _list_base(q, category, show).annotate(
        value=Coalesce(Subquery(lots, output_field=_MONEY), Decimal("0.00"), output_field=_MONEY)
    )
    allowed = _PUBLIC_SORT | {"-value"}
    return _list_values(base, sort if sort in allowed else "name", "value")


@dataclass(frozen=True)
class StockTotals:
    value: Decimal
    units: int
    mixed_vat: bool  # lots in stock were priced both with and without IVA


def stock_values_with_cost(variant_ids: Iterable[int]) -> dict[int, Decimal]:
    """Owner only: value at cost per variant, one aggregate query."""
    rows = (
        StockLot.objects.filter(
            variant_id__in=list(variant_ids), qty_left__gt=0, voided_at__isnull=True
        )
        .values("variant_id")
        .annotate(v=Sum(F("qty_left") * F("unit_cost"), output_field=_MONEY))
        .order_by()
    )
    return {r["variant_id"]: r["v"] for r in rows}


def stock_totals_with_cost() -> StockTotals:
    """Owner only: value of everything in stock, units, and whether IVA modes are mixed."""
    agg = StockLot.objects.filter(qty_left__gt=0, voided_at__isnull=True).aggregate(
        value=Sum(F("qty_left") * F("unit_cost"), output_field=_MONEY),
        units=Sum("qty_left"),
        modes=Count("cost_includes_vat", distinct=True),
    )
    return StockTotals(agg["value"] or Decimal("0.00"), agg["units"] or 0, (agg["modes"] or 0) > 1)


# ---- stock card ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class StockCard:
    variant_id: int
    product_id: int
    sku: str
    name_it: str
    name_en: str
    v1_it: str | None
    v1_en: str | None
    v2_it: str | None
    v2_en: str | None
    price: Decimal | None
    threshold: int
    active: bool
    ever_stocked: bool
    on_hand: int
    reserved: int
    damaged: int
    available: int
    state: str
    thumb: str
    siblings: tuple[dict[str, Any], ...]  # every variant of the product, `current` marks this one


def stock_card(variant_id: int) -> StockCard | None:
    """The numbers of one variant plus its sibling variants (2 queries, no cost)."""
    row = (
        _annotated()
        .filter(pk=variant_id)
        .values(
            "sku",
            "product_id",
            "price",
            "active",
            "low_stock_threshold",
            "ever_stocked",
            "on_hand_n",
            "reserved_n",
            "damaged_n",
            "available_n",
            name_it=F("product__name_it"),
            name_en=F("product__name_en"),
            thumb=thumb_subquery(),
            **LABEL_COLUMNS,
        )
        .first()
    )
    if row is None:
        return None
    siblings = tuple(
        {**s, "current": s["variant_id"] == variant_id}
        for s in _annotated()
        .filter(product_id=row["product_id"])
        .order_by("pk")
        .values("sku", "active", variant_id=F("pk"), available=F("available_n"), **LABEL_COLUMNS)
    )
    available = row["available_n"]
    return StockCard(
        variant_id=variant_id,
        product_id=row["product_id"],
        sku=row["sku"],
        name_it=row["name_it"],
        name_en=row["name_en"],
        v1_it=row["v1_it"],
        v1_en=row["v1_en"],
        v2_it=row["v2_it"],
        v2_en=row["v2_en"],
        price=row["price"],
        threshold=row["low_stock_threshold"],
        active=row["active"],
        ever_stocked=row["ever_stocked"],
        on_hand=row["on_hand_n"],
        reserved=row["reserved_n"],
        damaged=row["damaged_n"],
        available=available,
        state=rules.stock_state(available, row["low_stock_threshold"], row["ever_stocked"]),
        thumb=row["thumb"] or "",
        siblings=siblings,
    )


# ---- lots and movements -------------------------------------------------------------------------

_LOT_PUBLIC = ("id", "source", "received_on", "qty_in", "qty_left", "voided_at")


def _lots(variant_id: int, *cols: str) -> Rows:
    return (
        StockLot.objects.filter(variant_id=variant_id)
        .order_by("-received_on", "-id")
        .values(
            *_LOT_PUBLIC,
            *cols,
            purchase_id=F("purchase_line__purchase_id"),
            purchase_number=F("purchase_line__purchase__number"),
            invoice_ref=F("purchase_line__purchase__invoice_ref"),
            supplier_name=F("purchase_line__purchase__supplier__name"),
        )
    )


def lots_public(variant_id: int) -> Rows:
    """Lots of a variant, newest first, without costs."""
    return _lots(variant_id)


def lots_with_cost(variant_id: int) -> Rows:
    """Owner only: the same lots plus unit_cost and the IVA mode of that cost."""
    return _lots(variant_id, "unit_cost", "cost_includes_vat")


def _moves(variant_id: int, *cols: str) -> Rows:
    return (
        StockMovement.objects.filter(variant_id=variant_id)
        .order_by("-at", "-id")
        .values(
            "id",
            "kind",
            "on_hand_delta",
            "damaged_delta",
            "at",
            "reason",
            "batch",
            *cols,
            purchase_id=F("purchase_line__purchase_id"),
            # the transaction behind the move, by number (string lookups: no import of orders)
            purchase_number=F("purchase_line__purchase__number"),
            order_number=F("order_line__order__number"),
            purchase_return_id=F("purchase_return_line__purchase_return_id"),
            purchase_return_number=F("purchase_return_line__purchase_return__number"),
            customer_return_number=F("customer_return_line__customer_return__number"),
            user_name=person_name("user"),
        )
    )


def movements(variant_id: int) -> Rows:
    """Movements of a variant, newest first. No note (staff may see this)."""
    return _moves(variant_id)


def movements_with_notes(variant_id: int) -> Rows:
    """Owner only: the same rows with the free-text note."""
    return _moves(variant_id, "note")


# ---- low stock ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class LowRow:
    variant_id: int
    product_id: int
    sku: str
    name_it: str
    name_en: str
    label_it: str
    label_en: str
    available: int
    threshold: int
    state: str  # out | low


def _low_rows() -> Rows:
    """Active variants of active products that were ever stocked and are at or under their
    threshold (threshold 0 = sold out only). The SQL equals rules.stock_state in (out, low)."""
    return _list_base("", None, "").filter(
        active=True,
        product__active=True,
        ever_stocked=True,
        available_n__lte=F("low_stock_threshold"),
    )


def low_stock_count() -> int:
    return _low_rows().count()


def _label(*parts: str | None) -> str:
    return " / ".join(p for p in parts if p)


def low_stock(limit: int | None = None) -> list[LowRow]:
    """Lowest available first, then name. Uses `rules.stock_state` as the final word."""
    qs = _low_rows().order_by("available_n", "product__name_it", "pk")
    if limit is not None:
        qs = qs[:limit]
    rows = qs.values(
        "sku",
        "product_id",
        "low_stock_threshold",
        "ever_stocked",
        variant_id=F("pk"),
        available=F("available_n"),
        name_it=F("product__name_it"),
        name_en=F("product__name_en"),
        **LABEL_COLUMNS,
    )
    out: list[LowRow] = []
    for r in rows:
        state = rules.stock_state(r["available"], r["low_stock_threshold"], r["ever_stocked"])
        if state not in ("out", "low"):
            continue
        out.append(
            LowRow(
                variant_id=r["variant_id"],
                product_id=r["product_id"],
                sku=r["sku"],
                name_it=r["name_it"],
                name_en=r["name_en"] or r["name_it"],
                label_it=_label(r["v1_it"], r["v2_it"]),
                label_en=_label(r["v1_en"] or r["v1_it"], r["v2_en"] or r["v2_it"]),
                available=r["available"],
                threshold=r["low_stock_threshold"],
                state=state,
            )
        )
    return out


# ---- public view ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class PublicStock:
    """What a customer may learn: a state, and the number only when it is `low`."""

    state: Literal["ok", "low", "out"]
    available_hint: int | None


def public_variant_stock(variant_ids: Iterable[int]) -> dict[int, PublicStock]:
    """State per variant in one query. `never` (nothing ever received) counts as `out`; the
    exact number is given only for `low` (S5). Unknown ids are left out."""
    rows = (
        _annotated()
        .filter(pk__in=list(variant_ids))
        .values_list("pk", "available_n", "low_stock_threshold", "ever_stocked")
    )
    out: dict[int, PublicStock] = {}
    for pk, available, threshold, ever in rows:
        state = rules.stock_state(available, threshold, ever)
        if state == "low":
            out[pk] = PublicStock("low", max(available, 0))
        elif state == "ok":
            out[pk] = PublicStock("ok", None)
        else:
            out[pk] = PublicStock("out", None)
    return out


__all__ = [
    "LowRow",
    "PublicStock",
    "StockCard",
    "StockTotals",
    "add_state",
    "annotate_product_stock",
    "available_for",
    "clean_stock_params",
    "lots_public",
    "lots_with_cost",
    "low_stock",
    "low_stock_count",
    "movements",
    "movements_with_notes",
    "public_variant_stock",
    "stock_card",
    "stock_list",
    "stock_list_with_cost",
    "stock_totals_with_cost",
    "stock_values_with_cost",
]
