"""Purchase returns (plan-021): the lot picker, the list, the detail and the history.

Every function here shows purchase rates and credit amounts, so every one is `*_with_cost` in
spirit: the portal calls them for the owner only (D3). Selectors never write. Each list or picker
is one query (the detail takes three: header, lines, live allocations)."""

from datetime import date
from decimal import Decimal
from typing import Any

from django.db.models import Count, DecimalField, Exists, F, OuterRef, Q, QuerySet, Sum, Value
from django.db.models.functions import Coalesce, Greatest, Least, Lower, NullIf

from apps.audit.models import ActivityLog

from ..models import (
    LotSource,
    PurchasePayment,
    PurchaseReturn,
    PurchaseReturnLine,
    StockLot,
    Supplier,
)
from . import LABEL_COLUMNS, Rows, person_name, thumb_subquery
from .purchases import month_bounds

_MONEY = DecimalField(max_digits=14, decimal_places=2)
_ZERO = Decimal("0.00")
_VARIANT_LABELS = {k: F(f"variant__{v.name!s}") for k, v in LABEL_COLUMNS.items()}
PICKER_LIMIT = 60


def _live_lots(supplier_id: int) -> QuerySet[StockLot]:
    """Lots of purchases of this supplier that a return may take from: source purchase, lot and
    purchase live, units left."""
    return StockLot.objects.filter(
        source=LotSource.PURCHASE,
        voided_at__isnull=True,
        qty_left__gt=0,
        purchase_line__voided_at__isnull=True,
        purchase_line__purchase__voided_at__isnull=True,
        purchase_line__purchase__supplier_id=supplier_id,
    )


def _lot_rows(qs: QuerySet[StockLot]) -> Rows:
    """The picker row of each lot. `variant_free` = on_hand - reserved of the product (never
    below 0); `free` = what one return line may take: the smaller of that and the lot's units."""
    free = Greatest(
        Coalesce(F("variant__stock__on_hand"), 0) - Coalesce(F("variant__stock__reserved"), 0), 0
    )
    return (
        qs.annotate(variant_free=free)
        .filter(variant_free__gt=0)
        .values(
            "qty_left",
            "unit_cost",
            "cost_includes_vat",
            "received_on",
            "variant_id",
            "variant_free",
            lot_id=F("pk"),
            free=Least(F("qty_left"), F("variant_free")),
            purchase_id=F("purchase_line__purchase_id"),
            purchase_number=F("purchase_line__purchase__number"),
            purchase_date=F("purchase_line__purchase__date"),
            bought=F("qty_in"),
            sku=F("variant__sku"),
            product_id=F("variant__product_id"),
            name_it=F("variant__product__name_it"),
            name_en=F("variant__product__name_en"),
            product_active=F("variant__product__active"),
            thumb=thumb_subquery("variant__product_id"),
            **_VARIANT_LABELS,
        )
    )


def returnable_lots_with_cost(supplier_id: int, q: str = "", limit: int = PICKER_LIMIT) -> Rows:
    """The picker sheet: the supplier's lots with units in stock that are free to leave, grouped
    by product (shown name, variant, purchase date, id), at most `limit` lots (callers ask for
    limit + 1 to know when the list was cut). `q` matches product name,
    SKU and the purchase number (ACQ-...). One query."""
    qs = _live_lots(supplier_id)
    term = q.strip()
    if term:
        qs = qs.filter(
            Q(variant__product__name_it__icontains=term)
            | Q(variant__product__name_en__icontains=term)
            | Q(variant__sku__icontains=term)
            | Q(purchase_line__purchase__number__icontains=term)
        )
    shown = Lower(
        Coalesce(NullIf("variant__product__name_en", Value("")), "variant__product__name_it")
    )
    rows = _lot_rows(qs).order_by(shown, "variant__product_id", "variant_id", "received_on", "pk")
    return rows[: max(limit, 0)]


def return_lot_with_cost(lot_id: int, supplier_id: int) -> dict[str, Any] | None:
    """One picker row, only when the lot is returnable for that supplier (another supplier's lot,
    a used-up, voided or fully reserved one is None). One query."""
    return _lot_rows(_live_lots(supplier_id).filter(pk=lot_id)).first()


def return_lots_with_cost(lot_ids: list[int], supplier_id: int) -> dict[int, dict[str, Any]]:
    """The picker rows of several lots (the lines a form shows again after a refused save), by lot
    id; a lot that is no longer returnable for that supplier is missing. One query."""
    if not lot_ids:
        return {}
    rows = _lot_rows(_live_lots(supplier_id).filter(pk__in=lot_ids))
    return {r["lot_id"]: r for r in rows}


def _has_returnable_stock() -> Exists:
    """A supplier has at least one lot a return could take from (units left and free of
    reservations)."""
    lots = (
        _live_lots_any()
        .annotate(
            variant_free=Greatest(
                Coalesce(F("variant__stock__on_hand"), 0)
                - Coalesce(F("variant__stock__reserved"), 0),
                0,
            )
        )
        .filter(variant_free__gt=0)
    )
    return Exists(lots.filter(purchase_line__purchase__supplier_id=OuterRef("pk")))


def return_suppliers() -> Rows:
    """Suppliers with at least one lot a return could take from, by name: {id, name}. An inactive
    supplier still shows while it has such stock. One query."""
    return return_supplier_options()


def return_supplier_options(q: str = "", keep: int | None = None) -> Rows:
    """The return form's supplier combo, by name: {id, name}. `return_suppliers()` whose name holds
    `q`, plus `keep` (the supplier the form already chose) even when it has no stock to take back
    any more. One query; the view pages it."""
    cond = Q(_has_returnable_stock())
    if keep:
        cond |= Q(pk=keep)
    rows = Supplier.objects.filter(cond)
    term = q.strip()
    if term:
        rows = rows.filter(name__icontains=term)
    return rows.order_by("name", "id").values("id", "name")


def return_supplier_option(supplier_id: int | None) -> dict[str, Any] | None:
    """The chosen supplier for the return form's one server-drawn option: any supplier that exists
    (a refused form keeps a supplier whose stock is gone). One query, none without an id."""
    if not supplier_id:
        return None
    row = Supplier.objects.filter(pk=supplier_id).values("id", "name").first()
    return dict(row) if row else None


def _live_lots_any() -> QuerySet[StockLot]:
    return StockLot.objects.filter(
        source=LotSource.PURCHASE,
        voided_at__isnull=True,
        qty_left__gt=0,
        purchase_line__voided_at__isnull=True,
        purchase_line__purchase__voided_at__isnull=True,
    )


def return_filter_suppliers(keep: int | None) -> Rows:
    """The list's supplier filter: suppliers that are active, have a return, or are `keep` (the one
    already chosen). One query."""
    has_return = PurchaseReturn.objects.filter(supplier_id=OuterRef("pk"))
    cond: Q = Q(active=True) | Q(Exists(has_return))
    if keep:
        cond = cond | Q(pk=keep)
    return Supplier.objects.filter(cond).order_by("name", "id").values("id", "name")


# ---- list ---------------------------------------------------------------------------------------

_LIST_COLUMNS = (
    "id",
    "number",
    "date",
    "supplier_id",
    "credit_ref",
    "credit_total",
    "created_by_id",
    "created_at",
    "voided_at",
)


# the list's filter cards beside "All": dated this month, live, voided
RETURN_SHOWS = ("month", "live", "voided")


def _return_base(q: str = "", supplier_id: int | None = None) -> QuerySet[PurchaseReturn]:
    """Returns matching the search and the supplier. `q` matches the number, supplier name, credit
    note number, product name and SKU."""
    qs = PurchaseReturn.objects.all()
    term = q.strip()
    if term:
        lines = PurchaseReturnLine.objects.filter(purchase_return_id=OuterRef("pk")).filter(
            Q(variant__sku__icontains=term)
            | Q(variant__product__name_it__icontains=term)
            | Q(variant__product__name_en__icontains=term)
        )
        qs = qs.filter(
            Q(number__icontains=term)
            | Q(supplier__name__icontains=term)
            | Q(credit_ref__icontains=term)
            | Exists(lines)
        )
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    return qs


def _show_conditions(today: date) -> dict[str, Q]:
    first, following = month_bounds(today)
    return {
        "month": Q(date__gte=first, date__lt=following),
        "live": Q(voided_at__isnull=True),
        "voided": Q(voided_at__isnull=False),
    }


def return_list_with_cost(
    q: str = "",
    supplier_id: int | None = None,
    voided: bool | None = None,
    *,
    month_of: date | None = None,
) -> Rows:
    """Returns, newest first, with `line_count` and `pcs`. `q` matches the number, supplier name,
    credit note number, product name and SKU. `voided` True keeps only voided returns, False only
    live ones, None all; `month_of` keeps the returns dated in that day's month. One query per
    page."""
    qs = _return_base(q, supplier_id)
    if voided is True:
        qs = qs.filter(voided_at__isnull=False)
    elif voided is False:
        qs = qs.filter(voided_at__isnull=True)
    if month_of is not None:
        qs = qs.filter(_show_conditions(month_of)["month"])
    return (
        qs.values(
            *_LIST_COLUMNS, supplier_name=F("supplier__name"), author=person_name("created_by")
        )
        .annotate(line_count=Count("lines"), pcs=Coalesce(Sum("lines__qty"), 0))
        .order_by("-date", "-id")
    )


def return_show_counts(
    q: str = "", supplier_id: int | None = None, *, today: date
) -> dict[str, int]:
    """How many returns each filter card gives for this search and supplier, in one query. Keys:
    `all`, `month`, `live`, `voided`."""
    counts: dict[str, Any] = {"all": Count("pk")}
    counts.update({k: Count("pk", filter=c) for k, c in _show_conditions(today).items()})
    totals = _return_base(q, supplier_id).aggregate(**counts)
    return {key: int(value or 0) for key, value in totals.items()}


def month_credit_with_cost(today: date) -> dict[str, Any]:
    """The credit of the live returns dated in today's month: `value` (Decimal) and `count`. One
    query."""
    first, following = month_bounds(today)
    row = PurchaseReturn.objects.filter(
        voided_at__isnull=True, date__gte=first, date__lt=following
    ).aggregate(value=Coalesce(Sum("credit_total"), _ZERO, output_field=_MONEY), count=Count("pk"))
    return {"value": row["value"], "count": int(row["count"] or 0)}


# ---- detail -------------------------------------------------------------------------------------


def return_detail_with_cost(return_id: int) -> dict[str, Any] | None:
    """One return for its page, or None. The header fields plus `voided_by_name`, `author`,
    `header_id` (the credit header), `lines` (qty, unit_cost, line_total, product columns and the
    purchase it came from), `lines_total`, `qty`, `allocations` (LIVE parts of the credit: where
    it was used, [{purchase_id, number, amount, paid_on}]) and `credit_now` (what is still
    credit: 0 once voided). Three queries."""
    head = (
        PurchaseReturn.objects.filter(pk=return_id)
        .values(
            *_LIST_COLUMNS,
            "note",
            "void_reason",
            supplier_name=F("supplier__name"),
            author=person_name("created_by"),
            voided_by_name=person_name("voided_by"),
            header_id=F("credit_header__id"),
        )
        .first()
    )
    if head is None:
        return None
    lines = list(
        PurchaseReturnLine.objects.filter(purchase_return_id=return_id)
        .order_by("position", "id")
        .values(
            "id",
            "lot_id",
            "variant_id",
            "qty",
            "unit_cost",
            "cost_includes_vat",
            line_total=F("qty") * F("unit_cost"),
            purchase_id=F("lot__purchase_line__purchase_id"),
            purchase_number=F("lot__purchase_line__purchase__number"),
            purchase_date=F("lot__purchase_line__purchase__date"),
            sku=F("variant__sku"),
            product_id=F("variant__product_id"),
            name_it=F("variant__product__name_it"),
            name_en=F("variant__product__name_en"),
            thumb=thumb_subquery("variant__product_id"),
            **_VARIANT_LABELS,
        )
    )
    allocations = list(
        PurchasePayment.objects.filter(
            supplier_payment__purchase_return_id=return_id, voided_at__isnull=True
        )
        .order_by("purchase__number", "id")
        .values("purchase_id", "amount", "paid_on", number=F("purchase__number"))
    )
    placed = sum((a["amount"] for a in allocations), _ZERO)
    return {
        **head,
        "lines": lines,
        "lines_total": sum((ln["line_total"] for ln in lines), _ZERO),
        "qty": sum(ln["qty"] for ln in lines),
        "allocations": allocations,
        "credit_now": _ZERO if head["voided_at"] is not None else head["credit_total"] - placed,
    }


def return_history(return_id: int) -> Rows:
    """The log rows of this return, newest first: {id, action, at, data, actor_name}."""
    return (
        ActivityLog.objects.filter(object_type="stock.purchase_return", object_id=str(return_id))
        .order_by("-at", "-id")
        .values("id", "action", "at", "data", actor_name=person_name("actor"))
    )
