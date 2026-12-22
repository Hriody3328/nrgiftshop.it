"""The supplier ledger (plan-020 v3 B): purchases (+) and payments (-) of one supplier in date
order with a running balance. All of it is money, so the function is `*_with_cost` and for the
owner only (D3).

It is a query, never a stored table: one raw SQL `UNION ALL` of purchases, supplier payment
headers and single-purchase payments, with `SUM() OVER (ORDER BY ...)` for the running balance.
Allocations (the parts of a header on purchases) are never rows: they would count money twice.
Untracked purchases (plan-018, made before payments were tracked) are left out and counted.
Values reach the SQL only as `params`.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from django.db import connection
from django.db.models import Count, F, Q

from ..models import PayState, Purchase, PurchasePayment
from .purchases import with_money

_ZERO = Decimal("0.00")
PER_PAGE = 100

# kind: purchases before payments on one date. src: header (supplier payment), purchase, single.
_KIND_PURCHASE, _KIND_PAYMENT = 0, 1
_SRC_PURCHASE, _SRC_HEADER, _SRC_SINGLE = 0, 1, 2
_SRC_NAMES = {_SRC_PURCHASE: "purchase", _SRC_HEADER: "header", _SRC_SINGLE: "single"}

# `effect` is what the row adds to the balance: + payable, - amount, 0 when voided. The payable
# is the bill total, else the lines that count (live ones, or those the void itself took out):
# the same rule as selectors.purchases.with_money.
_ROWS_CTE = """
WITH r AS (
    SELECT p.date AS d, 0 AS kind, 0 AS src, p.id AS rid, p.id AS purchase_id,
           p.number AS number, p.invoice_ref AS invoice_ref, ''::text AS method,
           ''::text AS reference, ''::text AS origin,
           COALESCE(p.bill_total, (
               SELECT COALESCE(SUM(l.qty * l.unit_cost), 0) FROM stock_purchaseline l
               WHERE l.purchase_id = p.id AND (l.voided_at IS NULL OR l.voided_at = p.voided_at)
           )) AS amount,
           (p.voided_at IS NOT NULL) AS voided,
           (p.bill_total IS NULL AND NOT p.rates_include_vat) AS bill_total_missing
    FROM stock_purchase p
    WHERE p.supplier_id = %(sid)s AND p.pay_state <> %(untracked)s
      AND (%(sv)s OR p.voided_at IS NULL) AND (%(dt)s::date IS NULL OR p.date <= %(dt)s::date)
    UNION ALL
    SELECT sp.paid_on, 1, 1, sp.id, NULL::bigint, NULL::text, ''::text, sp.method,
           sp.reference, sp.origin, sp.amount, (sp.voided_at IS NOT NULL), false
    FROM stock_supplierpayment sp
    WHERE sp.supplier_id = %(sid)s
      AND (%(sv)s OR sp.voided_at IS NULL) AND (%(dt)s::date IS NULL OR sp.paid_on <= %(dt)s::date)
    UNION ALL
    SELECT pp.paid_on, 1, 2, pp.id, p.id, p.number, p.invoice_ref, pp.method, pp.reference,
           ''::text, pp.amount, (pp.voided_at IS NOT NULL), false
    FROM stock_purchasepayment pp JOIN stock_purchase p ON p.id = pp.purchase_id
    WHERE p.supplier_id = %(sid)s AND pp.supplier_payment_id IS NULL
      AND p.pay_state <> %(untracked)s
      AND (%(sv)s OR pp.voided_at IS NULL) AND (%(dt)s::date IS NULL OR pp.paid_on <= %(dt)s::date)
), e AS (
    SELECT r.*,
           CASE WHEN voided THEN 0 WHEN kind = 0 THEN amount ELSE -amount END AS effect
    FROM r
)
"""

# Static text only: every value reaches the SQL as a parameter.
_SUMMARY_SQL = (
    _ROWS_CTE  # noqa: S608
    + """
SELECT
    COALESCE(SUM(effect) FILTER (WHERE NOT inside), 0),
    COALESCE(SUM(effect) FILTER (WHERE kind = 0 AND inside), 0),
    COALESCE(SUM(-effect) FILTER (WHERE kind = 1 AND inside), 0),
    COUNT(*) FILTER (WHERE inside)
FROM (SELECT e.*, (%(df)s::date IS NULL OR d >= %(df)s::date) AS inside FROM e) x
"""
)

# One statement, one snapshot: the running balance is summed over EVERY row (rows before
# `date_from` too, so it already includes the opening balance) and the footer totals are window
# aggregates of the same rows, so the page and the footer can never disagree.
_PAGE_SQL = (
    _ROWS_CTE  # noqa: S608
    + """
, f AS (
    SELECT e.*, SUM(effect) OVER (ORDER BY d, kind, src, rid) AS running,
           (%(df)s::date IS NULL OR d >= %(df)s::date) AS inside
    FROM e
), g AS (
    SELECT f.*,
           COALESCE(SUM(effect) FILTER (WHERE NOT inside) OVER (), 0) AS opening,
           COALESCE(SUM(effect) FILTER (WHERE kind = 0 AND inside) OVER (), 0) AS tot_purchases,
           COALESCE(SUM(-effect) FILTER (WHERE kind = 1 AND inside) OVER (), 0) AS tot_paid,
           COUNT(*) FILTER (WHERE inside) OVER () AS cnt
    FROM f
)
SELECT d, kind, src, rid, purchase_id, number, invoice_ref, method, reference, origin,
       amount, voided, bill_total_missing, running, opening, tot_purchases, tot_paid, cnt
FROM g WHERE inside ORDER BY d, kind, src, rid LIMIT %(limit)s OFFSET %(offset)s
"""
)


@dataclass(frozen=True)
class LedgerAllocation:
    """The part of a supplier payment placed on one purchase."""

    purchase_id: int
    number: str
    amount: Decimal
    voided: bool


@dataclass(frozen=True)
class LedgerRow:
    """One ledger line. `debit` is a purchase (+), `credit` a payment (-); the other is 0.
    `balance` is the running balance after the row (> 0 Due, < 0 Credit); a voided row adds 0.
    `src`: "purchase", "header" (a supplier payment) or "single" (a payment on one purchase).
    `purchase_id` / `number` / `invoice_ref` are None / "" for a header. `origin` ("payment" or
    "overpaid"), `allocations` and `credit_now` are for headers only."""

    date: date
    kind: str
    src: str
    id: int
    purchase_id: int | None
    number: str | None
    invoice_ref: str
    method: str
    reference: str
    debit: Decimal
    credit: Decimal
    balance: Decimal
    voided: bool
    bill_total_missing: bool
    origin: str = ""
    allocations: list[LedgerAllocation] = field(default_factory=list)
    credit_now: Decimal = _ZERO


@dataclass(frozen=True)
class Ledger:
    """`opening` is the balance before `date_from` (0 without it). `total_purchases` and
    `total_paid` cover the rows from `date_from` to `date_to` (every page, voided rows left out).
    `closing` = opening + purchases - paid (> 0 Due, < 0 Credit). `untracked_count` counts the
    supplier's live untracked purchases, left out of the ledger. `overpaid_count` counts its live
    tracked purchases paid above their payable (money the ledger cannot place until it is moved
    to credit): the balance is off by their extra."""

    opening: Decimal
    rows: list[LedgerRow]
    total_purchases: Decimal
    total_paid: Decimal
    closing: Decimal
    untracked_count: int
    overpaid_count: int
    page: int
    pages: int
    has_next: bool
    row_count: int


def _allocations(header_ids: list[int]) -> dict[int, list[LedgerAllocation]]:
    out: dict[int, list[LedgerAllocation]] = {}
    if not header_ids:
        return out
    for a in (
        PurchasePayment.objects.filter(supplier_payment_id__in=header_ids)
        .order_by("purchase__number", "id")
        .values("supplier_payment_id", "purchase_id", "amount", "voided_at", "purchase__number")
    ):
        out.setdefault(a["supplier_payment_id"], []).append(
            LedgerAllocation(
                purchase_id=a["purchase_id"],
                number=a["purchase__number"],
                amount=a["amount"],
                voided=a["voided_at"] is not None,
            )
        )
    return out


def ledger_with_cost(
    supplier_id: int,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    show_voided: bool = False,
    per_page: int = PER_PAGE,
) -> Ledger:
    """The supplier's ledger (owner only). Queries per page: the rows with the footer totals (one
    statement, one snapshot), the purchase counts, and one for the allocations of the headers on
    the page (skipped when there is none)."""
    per_page = max(per_page, 1)
    params: dict[str, Any] = {
        "sid": supplier_id,
        "untracked": PayState.UNTRACKED.value,
        "sv": show_voided,
        "df": date_from,
        "dt": date_to,
    }
    page = max(page, 1)

    def fetch(n: int) -> list[tuple[Any, ...]]:
        with connection.cursor() as cur:
            cur.execute(_PAGE_SQL, {**params, "limit": per_page, "offset": (n - 1) * per_page})
            return cur.fetchall()

    fetched = fetch(page)
    if fetched:
        opening, total_purchases, total_paid, count = fetched[0][14:18]
    else:  # an empty ledger, or a page past the end: the summary alone, then the last page
        with connection.cursor() as cur:
            cur.execute(_SUMMARY_SQL, params)
            opening, total_purchases, total_paid, count = cur.fetchone()
        if count:
            page = -(-count // per_page)
            fetched = fetch(page)
            if fetched:
                opening, total_purchases, total_paid, count = fetched[0][14:18]
    pages = max(-(-count // per_page), 1)
    page = min(page, pages)
    allocs = _allocations([r[3] for r in fetched if r[2] == _SRC_HEADER])
    rows: list[LedgerRow] = []
    for r in fetched:
        d, kind, src, rid, purchase_id, number, invoice, method, ref, origin = r[:10]
        amount, voided, missing, running = r[10:14]
        parts = allocs.get(rid, []) if src == _SRC_HEADER else []
        placed = sum((a.amount for a in parts if not a.voided), _ZERO)
        rows.append(
            LedgerRow(
                date=d,
                kind="purchase" if kind == _KIND_PURCHASE else "payment",
                src=_SRC_NAMES[src],
                id=rid,
                purchase_id=purchase_id,
                number=number,
                invoice_ref=invoice or "",
                method=method,
                reference=ref,
                debit=amount if kind == _KIND_PURCHASE else _ZERO,
                credit=amount if kind == _KIND_PAYMENT else _ZERO,
                balance=running,
                voided=voided,
                bill_total_missing=missing,
                origin=origin,
                allocations=parts,
                credit_now=(amount - placed) if src == _SRC_HEADER and not voided else _ZERO,
            )
        )
    counts = with_money(
        Purchase.objects.filter(supplier_id=supplier_id, voided_at__isnull=True)
    ).aggregate(
        untracked=Count("pk", filter=Q(pay_state=PayState.UNTRACKED)),
        overpaid=Count("pk", filter=~Q(pay_state=PayState.UNTRACKED) & Q(paid__gt=F("payable"))),
    )
    untracked, overpaid = counts["untracked"], counts["overpaid"]
    return Ledger(
        opening=opening,
        rows=rows,
        total_purchases=total_purchases,
        total_paid=total_paid,
        closing=opening + total_purchases - total_paid,
        untracked_count=untracked,
        overpaid_count=overpaid,
        page=page,
        pages=pages,
        has_next=page < pages,
        row_count=count,
    )


__all__ = ["PER_PAGE", "Ledger", "LedgerAllocation", "LedgerRow", "ledger_with_cost"]
