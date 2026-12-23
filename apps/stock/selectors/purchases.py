"""Purchases list and detail, the product finder and owner hints (F3, F4).

Public functions select no cost column. `*_with_cost` functions are called only for a viewer
who passed `rules.can_see_purchase_costs` (owner, or the author inside the 24 h window).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import (
    Count,
    DecimalField,
    Exists,
    F,
    Max,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
)
from django.db.models.functions import Coalesce, Greatest

from apps.audit.models import ActivityLog
from apps.catalogue.models import Variant

from .. import rules
from ..models import (
    DUE_STATES,
    MovementKind,
    Purchase,
    PurchaseLine,
    PurchasePayment,
    PurchaseReturnLine,
    StockLot,
    StockMovement,
    Supplier,
    SupplierPayMethod,
)
from . import LABEL_COLUMNS, Rows, person_name, thumb_subquery

_MONEY = DecimalField(max_digits=14, decimal_places=2)
# Lines that count: the live ones, or (on a voided purchase) the ones the void itself took out,
# stamped with the header's `voided_at`. Lines removed by an earlier edit stay out of the size.
LIVE_LINES = Q(lines__voided_at__isnull=True) | Q(lines__voided_at=F("voided_at"))

_HEADER = (
    "id",
    "number",
    "pay_state",
    "date",
    "supplier_id",
    "invoice_ref",
    "rates_include_vat",
    "created_by_id",
    "created_at",
    "updated_at",
    "voided_at",
    "confirmed_at",
)


def _names() -> dict[str, Any]:
    return {
        "supplier_name": F("supplier__name"),
        "author": person_name("created_by"),
    }


PURCHASE_SHOWS = ("mine", "month", "due", "voided")
# A purchase with something to pay. Voided ones never count: their state is frozen at the void.
DUE = Q(voided_at__isnull=True, pay_state__in=DUE_STATES)


def month_bounds(today: date) -> tuple[date, date]:
    """First day of `today`'s month and first day of the next one (a range the date index uses)."""
    first = today.replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return first, following


def show_condition(show: str, *, author_id: int | None, today: date | None) -> Q | None:
    """One filter card: `mine` (entered by this user; needs `author_id`), `month` (dated in
    today's month; needs `today`), `due` (something to pay, from the stored state: no money
    column), `voided`. None for "All", an unknown card or a missing argument."""
    if show == "mine":
        return Q(created_by_id=author_id) if author_id else None
    if show == "month":
        if today is None:
            return None
        first, following = month_bounds(today)
        return Q(date__gte=first, date__lt=following)
    if show == "due":
        return DUE
    if show == "voided":
        return Q(voided_at__isnull=False)
    return None


def show_conditions(*, author_id: int, today: date) -> dict[str, Q]:
    """Every card that has a condition with these arguments."""
    conditions = {
        show: show_condition(show, author_id=author_id, today=today) for show in PURCHASE_SHOWS
    }
    return {show: c for show, c in conditions.items() if c is not None}


def _list_base(q: str, supplier_id: int | None) -> QuerySet[Purchase]:
    qs = Purchase.objects.all()
    term = q.strip()
    if term:
        lines = PurchaseLine.objects.filter(purchase_id=OuterRef("pk")).filter(
            Q(variant__sku__icontains=term)
            | Q(variant__product__name_it__icontains=term)
            | Q(variant__product__name_en__icontains=term)
        )
        qs = qs.filter(
            Q(supplier__name__icontains=term)
            | Q(invoice_ref__icontains=term)
            | Q(number__icontains=term)
            | Exists(lines)
        )
    if supplier_id:
        qs = qs.filter(supplier_id=supplier_id)
    return qs


def purchase_show_counts(
    *, q: str = "", supplier_id: int | None = None, author_id: int, today: date
) -> dict[str, int]:
    """How many purchases each filter card gives for this search and supplier, in one query.
    Keys: `all`, `mine`, `month`, `due`, `voided`. No money."""
    conditions = show_conditions(author_id=author_id, today=today)
    counts: dict[str, Any] = {"all": Count("pk")}
    counts.update({key: Count("pk", filter=cond) for key, cond in conditions.items()})
    totals = _list_base(q, supplier_id).aggregate(**counts)
    return {key: int(value or 0) for key, value in totals.items()}


def month_spend_with_cost(today: date) -> dict[str, Any]:
    """Owner only (S2): what the purchases dated in today's month cost, voided ones left out.
    `value` (Decimal), `units`, `count` (purchases) and `mixed_vat` (rates both with and
    without IVA, so the sum mixes the two)."""
    first, following = month_bounds(today)
    base = Purchase.objects.filter(voided_at__isnull=True, date__gte=first, date__lt=following)
    live = Q(lines__voided_at__isnull=True)
    money = base.aggregate(
        value=Coalesce(
            Sum(F("lines__qty") * F("lines__unit_cost"), filter=live, output_field=_MONEY),
            Decimal("0.00"),
            output_field=_MONEY,
        ),
        units=Coalesce(Sum("lines__qty", filter=live), 0),
    )
    heads = base.aggregate(count=Count("pk"), kinds=Count("rates_include_vat", distinct=True))
    return {
        "value": money["value"],
        "units": int(money["units"] or 0),
        "count": int(heads["count"] or 0),
        "mixed_vat": (heads["kinds"] or 0) > 1,
    }


def purchase_list(
    *,
    q: str = "",
    supplier_id: int | None = None,
    author_id: int | None = None,
    show: str = "",
    today: date | None = None,
) -> Rows:
    """Rows (dicts), newest first, with line and unit counts and the payment state; no money. `q`
    matches the supplier name, invoice reference, purchase number, product name and SKU only.
    `show` is one of PURCHASE_SHOWS (`mine` needs `author_id`, `month` needs `today`);
    `author_id` alone also keeps that author's rows."""
    qs = _list_base(q, supplier_id)
    condition = show_condition(show, author_id=author_id, today=today)
    if condition is not None:
        qs = qs.filter(condition)
    elif author_id:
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


# ---- supplier payments (plan-018): money, so D3 viewers only ------------------------------------


def _lines_total() -> Coalesce:
    """Per purchase: the lines that count (LIVE_LINES), as a subquery. Lines and payments are
    summed in separate subqueries: joining both would multiply each sum by the other's rows."""
    rows = (
        PurchaseLine.objects.filter(purchase_id=OuterRef("pk"))
        .filter(Q(voided_at__isnull=True) | Q(voided_at=OuterRef("voided_at")))
        .order_by()
        .values("purchase_id")
        .annotate(t=Sum(F("qty") * F("unit_cost"), output_field=_MONEY))
        .values("t")
    )
    return Coalesce(Subquery(rows, output_field=_MONEY), Decimal("0.00"), output_field=_MONEY)


def _paid_total() -> Coalesce:
    rows = (
        PurchasePayment.objects.filter(purchase_id=OuterRef("pk"), voided_at__isnull=True)
        .order_by()
        .values("purchase_id")
        .annotate(t=Sum("amount", output_field=_MONEY))
        .values("t")
    )
    return Coalesce(Subquery(rows, output_field=_MONEY), Decimal("0.00"), output_field=_MONEY)


def with_money(qs: QuerySet[Purchase]) -> QuerySet[Purchase]:
    """`lines_total`, `paid` (live payments) and `payable` (the bill total, else the lines) on each
    purchase. The one definition the services and the selectors share."""
    return qs.annotate(lines_total=_lines_total(), paid=_paid_total()).annotate(
        payable=Coalesce(F("bill_total"), F("lines_total"), output_field=_MONEY)
    )


def pay_summary_with_cost(purchase_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """Per purchase: total (lines), bill_total, payable, paid, due, over (paid above payable) and
    the payment types used, oldest first. Two queries. Viewer must pass can_see_purchase_costs."""
    ids = list(purchase_ids)
    if not ids:
        return {}
    rows = with_money(Purchase.objects.filter(pk__in=ids)).values(  # type: ignore[misc]
        "pk", "bill_total", "lines_total", "paid", "payable"
    )
    methods: dict[int, list[str]] = {}
    for pid, method in (
        PurchasePayment.objects.filter(purchase_id__in=ids, voided_at__isnull=True)
        .order_by("purchase_id", "paid_on", "id")
        .values_list("purchase_id", "method")
    ):
        seen = methods.setdefault(pid, [])
        if method not in seen:
            seen.append(method)
    return {
        r["pk"]: {
            "total": r["lines_total"],
            "bill_total": r["bill_total"],
            "payable": r["payable"],
            "paid": r["paid"],
            "due": rules.due(r["payable"], r["paid"]),
            "over": rules.overpaid(r["payable"], r["paid"]),
            "methods": [str(SupplierPayMethod(m).label) for m in methods.get(r["pk"], [])],
        }
        for r in rows
    }


def due_sum_with_cost(*, q: str = "", supplier_id: int | None = None) -> Decimal:
    """Owner only: what the purchases with something due still owe, for this search and supplier
    (the same set the Due card counts). One query."""
    qs = with_money(_list_base(q, supplier_id).filter(DUE))
    total = qs.aggregate(
        s=Coalesce(
            Sum(Greatest(F("payable") - F("paid"), Decimal("0.00")), output_field=_MONEY),
            Decimal("0.00"),
            output_field=_MONEY,
        )
    )["s"]
    return total


_PAYMENT_COLUMNS = (
    "id",
    "purchase_id",
    "supplier_payment_id",
    "paid_on",
    "method",
    "amount",
    "reference",
    "created_by_id",
    "created_at",
    "voided_at",
    "void_reason",
)


def _payment_rows(qs: QuerySet[PurchasePayment]) -> Rows:
    return qs.values(
        *_PAYMENT_COLUMNS,
        author=person_name("created_by"),
        voided_by_name=person_name("voided_by"),
    )


def payments_with_cost(purchase_id: int) -> Rows:
    """The payments of one purchase, voided ones included, oldest first. D3 viewers only."""
    return _payment_rows(
        PurchasePayment.objects.filter(purchase_id=purchase_id).order_by("paid_on", "id")
    )


def payment_with_cost(purchase_id: int, payment_id: int) -> dict[str, Any] | None:
    """One payment, only when it belongs to that purchase (a payment of another purchase is
    None, never shown through this one). D3 viewers only."""
    return _payment_rows(
        PurchasePayment.objects.filter(purchase_id=purchase_id, pk=payment_id)
    ).first()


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
            confirmed_by_name=person_name("confirmed_by"),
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
        # a voided return no longer holds the lot (Review 1 #6): its two movements do not count
        .exclude(
            kind__in=(MovementKind.SUPPLIER_RETURN, MovementKind.RETURN_VOID),
            purchase_return_line__purchase_return__voided_at__isnull=False,
        )
        .values_list("lot__purchase_line_id", flat=True)
    )
    return {i for i in gone | other if i is not None}


def returned_qty_by_line(purchase_id: int) -> dict[int, int]:
    """Units sent back to the supplier per purchase line (plan-021): {line id: qty} from the LIVE
    returns only, no money (staff may see it). One query."""
    rows = (
        PurchaseReturnLine.objects.filter(
            lot__purchase_line__purchase_id=purchase_id, purchase_return__voided_at__isnull=True
        )
        .values("lot__purchase_line_id")
        .annotate(n=Sum("qty"))
    )
    return {r["lot__purchase_line_id"]: r["n"] for r in rows}


def purchase_returns_with_cost(purchase_id: int) -> list[dict[str, Any]]:
    """Owner: the purchase returns that touch this purchase's lots, live ones first (then newest):
    {return_id, number, date, qty (units taken from THIS purchase), voided}. One query."""
    rows = (
        PurchaseReturnLine.objects.filter(lot__purchase_line__purchase_id=purchase_id)
        .values(
            "purchase_return_id",
            "purchase_return__number",
            "purchase_return__date",
            "purchase_return__voided_at",
        )
        .annotate(total=Sum("qty"))
    )
    out = [
        {
            "return_id": r["purchase_return_id"],
            "number": r["purchase_return__number"],
            "date": r["purchase_return__date"],
            "qty": r["total"],
            "voided": r["purchase_return__voided_at"] is not None,
        }
        for r in rows
    ]
    out.sort(key=lambda r: (r["voided"], -r["date"].toordinal(), -r["return_id"]))
    return out


def history(purchase_id: int) -> Rows:
    """Owner only: the log rows of this purchase, newest first (owner 2026-12-23)."""
    return (
        ActivityLog.objects.filter(object_type="stock.purchase", object_id=str(purchase_id))
        .order_by("-at", "-id")
        .values("id", "action", "at", "data", actor_name=person_name("actor"))
    )


@dataclass(frozen=True)
class HistoryRefs:
    """Owner only. What a purchase or purchase-return history needs to name the things its log
    rows hold by id: supplier names, purchase lines (variant, qty, rate) and variant rows (names,
    option columns, SKU). At most three queries, none when the rows name nothing."""

    suppliers: dict[int, str]
    lines: dict[int, dict[str, Any]]
    variants: dict[int, dict[str, Any]]


def _ids(values: Iterable[Any]) -> set[int]:
    out: set[int] = set()
    for value in values:
        if isinstance(value, bool):
            continue
        try:
            out.add(int(value))
        except (TypeError, ValueError):
            continue
    return out


def _named_in(data: Any) -> tuple[set[int], set[int], set[int]]:
    """(supplier ids, purchase line ids, variant ids) one log row's data names."""
    if not isinstance(data, dict):
        return set(), set(), set()
    changes = data.get("changes")
    pair = changes.get("supplier_id") if isinstance(changes, dict) else None
    suppliers = _ids(pair if isinstance(pair, list) else [])
    lines, variants = set(), set()
    detail = data.get("lines")
    if isinstance(detail, dict):  # a purchase edit: changed / removed line ids, added lines
        changed = detail.get("changed")
        lines |= _ids(changed.keys() if isinstance(changed, dict) else [])
        removed = detail.get("removed")
        lines |= _ids(removed if isinstance(removed, list) else [])
        detail = detail.get("added")
    if isinstance(detail, list):  # added lines, or the lines of a new purchase / return
        variants |= _ids(row.get("variant_id") for row in detail if isinstance(row, dict))
    return suppliers, lines, variants


def history_refs(rows: Iterable[dict[str, Any]]) -> HistoryRefs:
    """Owner only: the names behind the ids of these log rows (see HistoryRefs)."""
    supplier_ids: set[int] = set()
    line_ids: set[int] = set()
    variant_ids: set[int] = set()
    for row in rows:
        s, ln, v = _named_in(row.get("data"))
        supplier_ids |= s
        line_ids |= ln
        variant_ids |= v
    lines: dict[int, dict[str, Any]] = {
        r["id"]: dict(r)
        for r in PurchaseLine.objects.filter(pk__in=line_ids).values(
            "id", "variant_id", "qty", "unit_cost"
        )
    }
    variant_ids |= {r["variant_id"] for r in lines.values()}
    variants: dict[int, dict[str, Any]] = {
        r["variant_id"]: dict(r)
        for r in Variant.objects.filter(pk__in=variant_ids).values(
            "sku",
            variant_id=F("pk"),
            name_it=F("product__name_it"),
            name_en=F("product__name_en"),
            **LABEL_COLUMNS,
        )
    }
    suppliers = dict(Supplier.objects.filter(pk__in=supplier_ids).values_list("pk", "name"))
    return HistoryRefs(suppliers=suppliers, lines=lines, variants=variants)


# ---- the product finder -------------------------------------------------------------------------


def _variant_rows(qs: QuerySet[Variant]) -> Rows:
    sibling_count = Variant.objects.filter(product_id=OuterRef("product_id")).values("product_id")
    return qs.values(
        "sku",
        "product_id",
        "active",
        "price",  # the selling price (public): the owner's purchase form shows and may change it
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


def supplier_options(q: str = "", keep: int | None = None) -> Rows:
    """The purchase form's supplier combo, by name: {id, name}. Active suppliers whose name holds
    `q`, plus `keep` when it is an inactive supplier that has purchases (an edit page keeps the
    purchase's own supplier selectable; an unrelated id adds nothing). One query; the view pages
    it."""
    cond = Q(active=True)
    if keep:
        cond |= Q(pk=keep) & Q(Exists(Purchase.objects.filter(supplier_id=OuterRef("pk"))))
    rows = Supplier.objects.filter(cond)
    term = q.strip()
    if term:
        rows = rows.filter(name__icontains=term)
    return rows.order_by("name", "id").values("id", "name")


def supplier_option(supplier_id: int | None, keep: int | None = None) -> dict[str, Any] | None:
    """The chosen supplier for the combo's one server-drawn option, by the same rule as
    `supplier_options` (None when it may not be chosen). One query, none without an id."""
    if not supplier_id:
        return None
    return supplier_options(keep=keep).filter(pk=supplier_id).first()
