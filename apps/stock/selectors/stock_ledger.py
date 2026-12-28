"""The stock ledger (plan-029 B): every movement of a product or a variant in booking order with a
running balance of the sellable stock, or, without a product, the movements that match a filter.

One raw SQL statement, one snapshot. The order of the steps is the point of this module:
  g   the movements, one row per action (a sale from two lots is one row);
  r   the running balance over EVERY row of the product, before any filter;
  x   opening, closing and the range;
  f   only now the type / number / party filters, so a hidden row never changes a balance.
(The ORM would put such a filter inside the window's own query.)

`at` is the booking time: the moment the stock changed. A sale is booked when it is delivered or
sold at the counter. The balance is `VariantStock.on_hand`: reserved units are still in it, damaged
units are not.

`ledger` is safe for staff: it neither selects nor searches a cost, a note or the number of a
purchase return. `ledger_with_cost` is for the owner only (D3). Orders are joined by table name:
stock never imports them. Values reach the SQL only as `params`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db import connection
from django.db.models import CharField, F, Q, Value
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone

from apps.catalogue.models import Product, Variant
from apps.core.privacy import ERASED_DOMAIN

from ..models import MovementKind as K
from . import LABEL_COLUMNS, Rows

PER_PAGE = 100
_CENT = Decimal("0.01")

# transaction type (the filter) -> movement kinds
TYPES: dict[str, tuple[str, ...]] = {
    "purchase": (K.PURCHASE_IN, K.PURCHASE_FIX),
    "sale": (K.SALE_OUT,),
    "sales_return": (K.CUSTOMER_RETURN, K.RETURN_DAMAGED),
    "purchase_return": (K.SUPPLIER_RETURN, K.RETURN_VOID),
    "adjustment": (K.ADJUST_IN, K.ADJUST_OUT),
    "damaged": (K.DAMAGED_IN, K.WRITE_OFF, K.REPAIR_IN),
}
_TYPE_OF = {str(kind): name for name, kinds in TYPES.items() for kind in kinds}


@dataclass(frozen=True)
class Filters:
    """`variant_ids`: the chosen product's variants, None = every product (then there is no
    balance). `walk_in`: the words shown for a store sale without a name; the party filter
    searches them too."""

    variant_ids: tuple[int, ...] | None = None
    date_from: date | None = None
    date_to: date | None = None
    type: str = ""
    number: str = ""
    party: str = ""
    walk_in: str = "Walk-in customer"

    @property
    def hides_rows(self) -> bool:
        return bool(self.type or self.number or self.party)


@dataclass(frozen=True)
class StockLedgerRow:
    at: datetime
    kind: str
    type: str
    variant_id: int
    qty: int  # change of the sellable stock, signed
    damaged: int  # change of the damaged stock, signed
    balance: int | None  # sellable stock after the row; None without a product
    reason: str
    by: str  # "" = the system
    number: str
    purchase_id: int | None
    order_number: str
    customer_return_number: str
    purchase_return_id: int | None  # owner only, else None
    doc_date: date | None  # the purchase's (owner: also the return's) own date
    party: str
    sale_price: Decimal | None
    # owner only (`ledger_with_cost`)
    cost: Decimal | None = None
    cost_is_average: bool = False
    cost_includes_vat: bool | None = None  # None: no cost, or lots of both IVA modes
    note: str = ""

    @property
    def qty_in(self) -> int:
        return max(self.qty, 0)

    @property
    def qty_out(self) -> int:
        return max(-self.qty, 0)


@dataclass(frozen=True)
class StockLedger:
    """`opening` / `closing` cover every movement (None without a product); `total_in`,
    `total_out`, `total_damaged` and `count` cover the rows that pass the filters, on every page."""

    rows: list[StockLedgerRow]
    opening: int | None
    closing: int | None
    total_in: int
    total_out: int
    total_damaged: int
    count: int
    page: int
    pages: int


# --- SQL: static text only, every value is a parameter -------------------------------------------

_COST_G = """,
        SUM(c.unit * GREATEST(ABS(m.on_hand_delta), ABS(m.damaged_delta)))
            / NULLIF(SUM(GREATEST(ABS(m.on_hand_delta), ABS(m.damaged_delta)))
                     FILTER (WHERE c.unit IS NOT NULL), 0) AS cost,
        COALESCE(MIN(c.unit) <> MAX(c.unit), false) AS cost_avg,
        BOOL_AND(c.vat) AS vat_all, BOOL_OR(c.vat) AS vat_any, MAX(m.note) AS note"""

# The cost behind a movement: the rate frozen on a purchase return line, the damaged lot's own rate,
# else the lot's (corrected) rate. Sales and customer returns show the selling price instead.
_COST_JOIN = """
    LEFT JOIN stock_purchasereturnline cpl ON cpl.id = m.purchase_return_line_id
    LEFT JOIN stock_damagedlot cdl ON cdl.id = m.damaged_lot_id
    LEFT JOIN stock_stocklot cl ON cl.id = m.lot_id
    LEFT JOIN LATERAL (
        SELECT COALESCE(cpl.unit_cost, cdl.unit_cost, cl.unit_cost) AS unit,
               CASE WHEN cpl.id IS NOT NULL THEN cpl.cost_includes_vat
                    WHEN cdl.id IS NOT NULL THEN cdl.cost_includes_vat
                    ELSE cl.cost_includes_vat END AS vat
        WHERE m.order_line_id IS NULL
    ) c ON true"""

_HEAD = """
WITH g AS (
    SELECT m.kind, m.variant_id, m.order_line_id, m.purchase_line_id, m.purchase_return_line_id,
        m.customer_return_line_id, m.supplier_credit_id, m.reason,
        MIN(m.at) AS at, MIN(m.id) AS mid, MIN(m.user_id) AS user_id,
        SUM(m.on_hand_delta)::int AS qty, SUM(m.damaged_delta)::int AS dmg"""

_BODY = """
    WHERE (%(vids)s::bigint[] IS NULL OR m.variant_id = ANY(%(vids)s::bigint[]))
      AND (%(slack_from)s::timestamptz IS NULL OR m.at >= %(slack_from)s::timestamptz)
      AND (%(slack_to)s::timestamptz IS NULL OR m.at < %(slack_to)s::timestamptz)
    GROUP BY m.batch, m.kind, m.variant_id, m.order_line_id, m.purchase_line_id,
        m.purchase_return_line_id, m.customer_return_line_id, m.supplier_credit_id, m.reason
), r AS (
    SELECT g.*, SUM(qty) OVER (ORDER BY at, mid)::int AS running,
           (%(start)s::timestamptz IS NULL OR at >= %(start)s::timestamptz) AS inside
    FROM g WHERE %(end)s::timestamptz IS NULL OR at < %(end)s::timestamptz
), x AS (
    SELECT COALESCE(SUM(qty) FILTER (WHERE NOT inside), 0)::int AS opening,
           COALESCE(SUM(qty), 0)::int AS closing
    FROM r
), d AS (
    SELECT r.*, p.id AS purchase_id, o.number AS order_number, cr.number AS creturn_number,
        ol.unit_price AS sale_price,
        COALESCE(NULLIF(u.full_name, ''), u.email, '') AS by_name,
        CASE WHEN o.id IS NOT NULL THEN COALESCE(
                 NULLIF(o.name, ''), NULLIF(ou.full_name, ''),
                 CASE WHEN ou.email NOT LIKE %(erased)s THEN NULLIF(ou.email, '') END,
                 CASE WHEN o.email NOT LIKE %(erased)s THEN NULLIF(o.email, '') END,
                 CASE WHEN o.channel = 'store' THEN %(walk_in)s::text ELSE '' END)
             ELSE COALESCE(s.name, '') END AS party,"""

_DOC_STAFF = """
        COALESCE(p.number, cr.number, o.number, '') AS number,
        NULL::bigint AS preturn_id, p.date AS doc_date"""
_DOC_OWNER = """
        COALESCE(p.number, cr.number, o.number, pr.number, '') AS number,
        pr.id AS preturn_id, COALESCE(p.date, pr.date) AS doc_date"""

_TAIL = """
    FROM r
    LEFT JOIN stock_purchaseline pl ON pl.id = r.purchase_line_id
    LEFT JOIN stock_purchase p ON p.id = pl.purchase_id
    LEFT JOIN stock_purchasereturnline prl ON prl.id = r.purchase_return_line_id
    LEFT JOIN stock_purchasereturn pr ON pr.id = prl.purchase_return_id
    LEFT JOIN stock_suppliercredit sc ON sc.id = r.supplier_credit_id
    LEFT JOIN stock_supplier s ON s.id = COALESCE(p.supplier_id, pr.supplier_id, sc.supplier_id)
    LEFT JOIN orders_orderline ol ON ol.id = r.order_line_id
    LEFT JOIN orders_order o ON o.id = ol.order_id
    LEFT JOIN accounts_user ou ON ou.id = o.user_id
    LEFT JOIN orders_customerreturnline crl ON crl.id = r.customer_return_line_id
    LEFT JOIN orders_customerreturn cr ON cr.id = crl.customer_return_id
    LEFT JOIN accounts_user u ON u.id = r.user_id
    WHERE r.inside
), f AS (
    SELECT * FROM d
    WHERE (%(kinds)s::text[] IS NULL OR kind = ANY(%(kinds)s::text[]))
      AND (%(number)s::text IS NULL OR number ILIKE %(number)s::text)
      AND (%(party)s::text IS NULL OR party ILIKE %(party)s::text)
), t AS (
    SELECT COUNT(*)::int AS cnt, COALESCE(SUM(qty) FILTER (WHERE qty > 0), 0)::int AS tin,
           COALESCE(-SUM(qty) FILTER (WHERE qty < 0), 0)::int AS tout,
           COALESCE(SUM(dmg), 0)::int AS tdmg
    FROM f
), page AS (
    SELECT * FROM f ORDER BY at, mid LIMIT %(limit)s
    OFFSET (SELECT CASE WHEN %(newest)s THEN GREATEST(cnt - %(limit)s, 0)
                        ELSE LEAST(%(offset)s, GREATEST((cnt - 1) / %(limit)s, 0) * %(limit)s) END
            FROM t)
)
SELECT x.opening, x.closing, t.cnt, t.tin, t.tout, t.tdmg, page.mid, page.at, page.kind,
    page.variant_id, page.qty, page.dmg, page.running, page.reason, page.by_name, page.number,
    page.purchase_id, page.order_number, page.creturn_number, page.preturn_id, page.doc_date,
    page.party, page.sale_price"""
_FROM = "\nFROM x CROSS JOIN t LEFT JOIN page ON true ORDER BY page.at, page.mid"
_COST_COLS = ", page.cost, page.cost_avg, page.vat_all, page.vat_any, page.note"
_MOVES = "\n    FROM stock_stockmovement m"

_STAFF_SQL = _HEAD + _MOVES + _BODY + _DOC_STAFF + _TAIL + _FROM
_OWNER_SQL = _HEAD + _COST_G + _MOVES + _COST_JOIN + _BODY + _DOC_OWNER + _TAIL + _COST_COLS + _FROM


def _midnight(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min))


def _like(text: str) -> str | None:
    if not text:
        return None
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _params(f: Filters) -> dict[str, Any]:
    start = _midnight(f.date_from) if f.date_from else None
    end = _midnight(f.date_to + timedelta(days=1)) if f.date_to else None
    # The rows of one action are written within moments. A day of slack keeps such a group whole
    # at both ends; the exact range is then cut on the group's first row.
    day = timedelta(days=1)
    return {
        "vids": list(f.variant_ids) if f.variant_ids is not None else None,
        "start": start,
        "end": end,
        # a balance needs everything before the range; a plain list does not
        "slack_from": start - day if start and f.variant_ids is None else None,
        "slack_to": end + day if end else None,
        "kinds": [str(k) for k in TYPES[f.type]] if f.type else None,
        "number": _like(f.number),
        "party": _like(f.party),
        "erased": f"%{ERASED_DOMAIN}",
        "walk_in": f.walk_in,
    }


def _row(r: Sequence[Any], balances: bool) -> StockLedgerRow:
    (at, kind, variant_id, qty, dmg, running, reason, by, number) = r[7:16]
    (purchase_id, order_number, creturn_number, preturn_id, doc_date, party, price) = r[16:23]
    extra: dict[str, Any] = {}
    if len(r) > 23:
        cost, cost_avg, vat_all, vat_any, note = r[23:28]
        mixed = vat_all != vat_any
        extra = {
            "cost": None if cost is None or mixed else cost.quantize(_CENT, rounding=ROUND_HALF_UP),
            "cost_is_average": bool(cost_avg or mixed),
            "cost_includes_vat": None if mixed else vat_all,
            "note": note or "",
        }
    return StockLedgerRow(
        at=at,
        kind=kind,
        type=_TYPE_OF.get(kind, ""),
        variant_id=variant_id,
        qty=qty,
        damaged=dmg,
        balance=running if balances else None,
        reason=reason,
        by=by,
        number=number,
        purchase_id=purchase_id,
        order_number=order_number or "",
        customer_return_number=creturn_number or "",
        purchase_return_id=preturn_id,
        doc_date=doc_date,
        party=party,
        sale_price=price,
        **extra,
    )


def _ledger(sql: str, f: Filters, page: int, per_page: int, newest: bool) -> StockLedger:
    page, per_page = max(page, 1), max(per_page, 1)
    params = {
        **_params(f),
        "limit": per_page,
        "offset": (page - 1) * per_page,
        "newest": newest,
    }
    with connection.cursor() as cur:
        cur.execute(sql, params)
        found = cur.fetchall()
    opening, closing, count, total_in, total_out, total_damaged = found[0][:6]
    balances = f.variant_ids is not None
    pages = 1 if newest else max(-(-count // per_page), 1)
    return StockLedger(
        rows=[_row(r, balances) for r in found if r[6] is not None],
        opening=opening if balances else None,
        closing=closing if balances else None,
        total_in=total_in,
        total_out=total_out,
        total_damaged=total_damaged,
        count=count,
        page=min(page, pages),
        pages=pages,
    )


def ledger(
    f: Filters, *, page: int = 1, per_page: int = PER_PAGE, newest: bool = False
) -> StockLedger:
    """One page (a page past the end is the last one), or with `newest` the newest `per_page`
    rows. Safe for staff."""
    return _ledger(_STAFF_SQL, f, page, per_page, newest)


def ledger_with_cost(
    f: Filters, *, page: int = 1, per_page: int = PER_PAGE, newest: bool = False
) -> StockLedger:
    """Owner only: the same rows with the cost, the note and the purchase return."""
    return _ledger(_OWNER_SQL, f, page, per_page, newest)


# --- the product picker --------------------------------------------------------------------------


def product_options(q: str = "") -> Rows:
    """{id, name} of every product, online or not, by English name (else the Italian one); `q`
    searches both names and the SKUs."""
    name = Coalesce(NullIf(F("name_en"), Value("")), F("name_it"), output_field=CharField())
    rows = Product.objects.annotate(name=name)
    if q:
        skus = Variant.objects.filter(sku__icontains=q).values("product_id")
        rows = rows.filter(Q(name_it__icontains=q) | Q(name_en__icontains=q) | Q(pk__in=skus))
    return rows.order_by("name", "pk").values("id", "name")


def product_of(variant_id: int) -> int | None:
    return Variant.objects.filter(pk=variant_id).values_list("product_id", flat=True).first()


def variants_of(product_id: int) -> Rows:
    """The product's variants with their counters, oldest first."""
    zero = Value(0)
    return (
        Variant.objects.filter(product_id=product_id)
        .order_by("pk")
        .values(
            "sku",
            variant_id=F("pk"),
            on_hand=Coalesce(F("stock__on_hand"), zero),
            reserved=Coalesce(F("stock__reserved"), zero),
            **LABEL_COLUMNS,
        )
    )
