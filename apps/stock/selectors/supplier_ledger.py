"""The supplier ledger (plan-020 v3 B, plan-021): purchases (+), payments (-), purchase returns (-)
and refunds received (+) of one supplier in date order with a running balance. All of it is
money, so the function is `*_with_cost` and for the owner only (D3).

It is a query, never a stored table: one raw SQL `UNION ALL` of purchases, supplier payment
headers (the credit header of a return is not one: the return is its own row), single-purchase
payments, returns and refunds, with `SUM() OVER (ORDER BY ...)` for the running balance.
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

# kind: purchases before the rest on one date. src: purchase, header (supplier payment), single
# (payment on one purchase), return (purchase return), refund (cash received back).
_SRC_PURCHASE, _SRC_HEADER, _SRC_SINGLE, _SRC_RETURN, _SRC_REFUND = 0, 1, 2, 3, 4
_SRC_NAMES = {
    _SRC_PURCHASE: "purchase",
    _SRC_HEADER: "header",
    _SRC_SINGLE: "single",
    _SRC_RETURN: "return",
    _SRC_REFUND: "refund",
}
_KIND_NAMES = {
    _SRC_PURCHASE: "purchase",
    _SRC_HEADER: "payment",
    _SRC_SINGLE: "payment",
    _SRC_RETURN: "return",
    _SRC_REFUND: "refund",
}

# The kinds that ADD to what the shop owes (the "Owed (+)" column); every other kind takes away.
_ADDING_KINDS = ("purchase", "refund")

# `effect` is what the row adds to the balance: + payable or + refund, - payment or - return,
# 0 when voided. The payable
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
           (p.bill_total IS NULL AND NOT p.rates_include_vat) AS bill_total_missing,
           NULL::bigint AS hid
    FROM stock_purchase p
    WHERE p.supplier_id = %(sid)s AND p.pay_state <> %(untracked)s
      AND (%(sv)s OR p.voided_at IS NULL) AND (%(dt)s::date IS NULL OR p.date <= %(dt)s::date)
    UNION ALL
    SELECT sp.paid_on, 1, 1, sp.id, NULL::bigint, NULL::text, ''::text, sp.method,
           sp.reference, sp.origin, sp.amount, (sp.voided_at IS NOT NULL), false, sp.id
    FROM stock_supplierpayment sp
    WHERE sp.supplier_id = %(sid)s AND sp.origin <> 'return'
      AND (%(sv)s OR sp.voided_at IS NULL) AND (%(dt)s::date IS NULL OR sp.paid_on <= %(dt)s::date)
    UNION ALL
    SELECT pp.paid_on, 1, 2, pp.id, p.id, p.number, p.invoice_ref, pp.method, pp.reference,
           ''::text, pp.amount, (pp.voided_at IS NOT NULL), false, NULL::bigint
    FROM stock_purchasepayment pp JOIN stock_purchase p ON p.id = pp.purchase_id
    WHERE p.supplier_id = %(sid)s AND pp.supplier_payment_id IS NULL
      AND p.pay_state <> %(untracked)s
      AND (%(sv)s OR pp.voided_at IS NULL) AND (%(dt)s::date IS NULL OR pp.paid_on <= %(dt)s::date)
    UNION ALL
    SELECT pr.date, 1, 3, pr.id, NULL::bigint, pr.number, pr.credit_ref, ''::text, ''::text,
           ''::text, pr.credit_total, (pr.voided_at IS NOT NULL), false, ch.id
    FROM stock_purchasereturn pr
    LEFT JOIN stock_supplierpayment ch ON ch.purchase_return_id = pr.id
    WHERE pr.supplier_id = %(sid)s
      AND (%(sv)s OR pr.voided_at IS NULL) AND (%(dt)s::date IS NULL OR pr.date <= %(dt)s::date)
    UNION ALL
    SELECT sr.paid_on, 1, 4, sr.id, NULL::bigint, NULL::text, ''::text, sr.method, sr.reference,
           ''::text, sr.amount, (sr.voided_at IS NOT NULL), false, NULL::bigint
    FROM stock_supplierrefund sr
    WHERE sr.supplier_id = %(sid)s
      AND (%(sv)s OR sr.voided_at IS NULL) AND (%(dt)s::date IS NULL OR sr.paid_on <= %(dt)s::date)
), e AS (
    SELECT r.*,
           CASE WHEN voided THEN 0 WHEN src IN (0, 4) THEN amount ELSE -amount END AS effect
    FROM r
)
"""

# Static text only: every value reaches the SQL as a parameter.
_SUMMARY_SQL = (
    _ROWS_CTE  # noqa: S608
    + """
SELECT
    COALESCE(SUM(effect) FILTER (WHERE NOT inside), 0),
    COALESCE(SUM(effect) FILTER (WHERE src = 0 AND inside), 0),
    COALESCE(SUM(-effect) FILTER (WHERE src IN (1, 2) AND inside), 0),
    COALESCE(SUM(-effect) FILTER (WHERE src = 3 AND inside), 0),
    COALESCE(SUM(effect) FILTER (WHERE src = 4 AND inside), 0),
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
           COALESCE(SUM(effect) FILTER (WHERE src = 0 AND inside) OVER (), 0) AS tot_purchases,
           COALESCE(SUM(-effect) FILTER (WHERE src IN (1, 2) AND inside) OVER (), 0) AS tot_paid,
           COALESCE(SUM(-effect) FILTER (WHERE src = 3 AND inside) OVER (), 0) AS tot_returns,
           COALESCE(SUM(effect) FILTER (WHERE src = 4 AND inside) OVER (), 0) AS tot_refunds,
           COUNT(*) FILTER (WHERE inside) OVER () AS cnt
    FROM f
)
SELECT d, kind, src, rid, purchase_id, number, invoice_ref, method, reference, origin,
       amount, voided, bill_total_missing, hid, running, opening, tot_purchases, tot_paid,
       tot_returns, tot_refunds, cnt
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
    """One ledger line. `debit` ("Owed (+)") is a purchase or a refund received, `credit` ("Paid /
    returned (-)") a payment or a purchase return; the other is 0. `balance` is the running
    balance after the row
    (> 0 Due, < 0 Credit); a voided row adds 0.
    `kind`: "purchase", "payment", "return" or "refund".
    `src`: "purchase", "header" (a supplier payment), "single" (a payment on one purchase),
    "return" or "refund". `purchase_id` / `number` / `invoice_ref` are None / "" for a header;
    a return row has number = RET-..., invoice_ref = the supplier's credit note no.; a refund
    row has no number. `origin` ("payment" or "overpaid"), `allocations` and `credit_now` are for
    headers and return rows (a return's credit header: "purchases paid / credit now")."""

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

    @property
    def adds(self) -> bool:
        """True when the row adds to what is owed (a purchase, a refund received): its amount is
        `debit`, the "Owed (+)" column; else it is `credit`, the "Paid / returned (-)" column."""
        return self.kind in _ADDING_KINDS


@dataclass(frozen=True)
class Ledger:
    """`opening` is the balance before `date_from` (0 without it). `total_purchases` and
    `total_paid`, `total_returns` and `total_refunds` cover the rows from `date_from` to `date_to`
    (every page, voided rows left out). `closing` = opening + purchases - paid - returns +
    refunds (> 0 Due, < 0 Credit); `total_debit` = purchases + refunds, `total_credit` = paid +
    returns. `untracked_count` counts the
    supplier's live untracked purchases, left out of the ledger. `overpaid_count` counts its live
    tracked purchases paid above their payable (money the ledger cannot place until it is moved
    to credit): the balance is off by their extra."""

    opening: Decimal
    rows: list[LedgerRow]
    total_purchases: Decimal
    total_paid: Decimal
    total_returns: Decimal
    total_refunds: Decimal
    closing: Decimal
    untracked_count: int
    overpaid_count: int
    page: int
    pages: int
    has_next: bool
    row_count: int

    @property
    def total_debit(self) -> Decimal:
        return self.total_purchases + self.total_refunds

    @property
    def total_credit(self) -> Decimal:
        return self.total_paid + self.total_returns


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


def _params(
    supplier_id: int, date_from: date | None, date_to: date | None, show_voided: bool
) -> dict[str, Any]:
    return {
        "sid": supplier_id,
        "untracked": PayState.UNTRACKED.value,
        "sv": show_voided,
        "df": date_from,
        "dt": date_to,
    }


def _summary(params: dict[str, Any]) -> tuple[Any, ...]:
    """(opening, purchases, paid, returns, refunds, row count) of the range, rows unread."""
    with connection.cursor() as cur:
        cur.execute(_SUMMARY_SQL, params)
        return tuple(cur.fetchone())


def ledger_row_count(
    supplier_id: int,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    show_voided: bool = False,
) -> int:
    """The number of ledger rows in the range, in one query (the viewer's pager: its rows are in
    the framed document)."""
    return int(_summary(_params(supplier_id, date_from, date_to, show_voided))[5])


def ledger_with_cost(
    supplier_id: int,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    show_voided: bool = False,
    per_page: int = PER_PAGE,
    newest: int | None = None,
) -> Ledger:
    """The supplier's ledger (owner only). Queries per page: the rows with the footer totals (one
    statement, one snapshot), the purchase counts, and one for the allocations of the headers on
    the page (skipped when there is none). `newest`: only the newest `newest` rows of the range,
    as one page (the PDF), read after the summary gives the count; `page` and `per_page` are not
    used then."""
    per_page = max(per_page, 1)
    params = _params(supplier_id, date_from, date_to, show_voided)
    page = max(page, 1)

    def fetch_at(offset: int) -> list[tuple[Any, ...]]:
        with connection.cursor() as cur:
            cur.execute(_PAGE_SQL, {**params, "limit": per_page, "offset": offset})
            return cur.fetchall()

    def fetch(n: int) -> list[tuple[Any, ...]]:
        return fetch_at((n - 1) * per_page)

    if newest is not None:
        per_page = max(newest, 1)
        totals = _summary(params)
        fetched = fetch_at(max(totals[5] - per_page, 0)) if totals[5] else []
        opening, total_purchases, total_paid, total_returns, total_refunds, count = (
            fetched[0][15:21] if fetched else totals
        )
        page = pages = 1
    else:
        fetched = fetch(page)
        if fetched:
            opening, total_purchases, total_paid, total_returns, total_refunds, count = fetched[0][
                15:21
            ]
        else:  # an empty ledger, or a page past the end: the summary alone, then the last page
            opening, total_purchases, total_paid, total_returns, total_refunds, count = _summary(
                params
            )
            if count:
                page = -(-count // per_page)
                fetched = fetch(page)
                if fetched:
                    opening, total_purchases, total_paid, total_returns, total_refunds, count = (
                        fetched[0][15:21]
                    )
        pages = max(-(-count // per_page), 1)
        page = min(page, pages)
    allocs = _allocations([r[13] for r in fetched if r[2] in (_SRC_HEADER, _SRC_RETURN) and r[13]])
    rows: list[LedgerRow] = []
    for r in fetched:
        d, _kind, src, rid, purchase_id, number, invoice, method, ref, origin = r[:10]
        amount, voided, missing, hid, running = r[10:15]
        has_header = src in (_SRC_HEADER, _SRC_RETURN)
        adds = _KIND_NAMES[src] in _ADDING_KINDS
        parts = allocs.get(hid, []) if has_header and hid else []
        placed = sum((a.amount for a in parts if not a.voided), _ZERO)
        rows.append(
            LedgerRow(
                date=d,
                kind=_KIND_NAMES[src],
                src=_SRC_NAMES[src],
                id=rid,
                purchase_id=purchase_id,
                number=number,
                invoice_ref=invoice or "",
                method=method,
                reference=ref,
                debit=amount if adds else _ZERO,
                credit=_ZERO if adds else amount,
                balance=running,
                voided=voided,
                bill_total_missing=missing,
                origin=origin,
                allocations=parts,
                credit_now=(amount - placed) if has_header and not voided else _ZERO,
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
        total_returns=total_returns,
        total_refunds=total_refunds,
        closing=opening + total_purchases - total_paid - total_returns + total_refunds,
        untracked_count=untracked,
        overpaid_count=overpaid,
        page=page,
        pages=pages,
        has_next=page < pages,
        row_count=count,
    )


__all__ = [
    "PER_PAGE",
    "Ledger",
    "LedgerAllocation",
    "LedgerRow",
    "ledger_row_count",
    "ledger_with_cost",
]
