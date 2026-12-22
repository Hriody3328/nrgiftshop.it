"""Supplier payments over several purchases (plan-020): what a supplier is owed, its credit and
its payment history. All of it is money, so every function is `*_with_cost` and for the owner only
(D3). Credit is derived here and never stored: the sum of live supplier payment headers minus the
live allocations placed on purchases.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.db import connection
from django.db.models import Count, DecimalField, F, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce, Greatest

from .. import rules
from ..models import (
    Purchase,
    PurchasePayment,
    PurchaseReturnLine,
    SupplierCredit,
    SupplierPayment,
    SupplierPayMethod,
    SupplierRefund,
)
from . import Rows, person_name
from .purchases import DUE, due_sum_with_cost, pay_summary_with_cost, with_money

_MONEY = DecimalField(max_digits=14, decimal_places=2)
_ZERO = Decimal("0.00")
DUE_LIST_LIMIT = 200  # the Pay supplier screen lists at most this many purchases (AC2)


@dataclass(frozen=True)
class DuePurchases:
    """The oldest purchases a supplier still has to be paid for. `rows` are dicts: id, number,
    date, invoice_ref, pay_state, rates_include_vat, bill_total_missing (an excl.-IVA purchase
    with no bill total: it cannot be paid yet), total (payable), paid, due. `more` is True when
    newer ones were left out because of `limit`."""

    rows: list[dict[str, Any]]
    more: bool


def due_purchases_with_cost(supplier_id: int, limit: int = DUE_LIST_LIMIT) -> DuePurchases:
    """Live purchases of the supplier with something due, oldest first (date, then id). One query
    (limit + 1 rows, so `more` needs no count)."""
    qs = (
        with_money(Purchase.objects.filter(supplier_id=supplier_id).filter(DUE))
        .filter(payable__gt=F("paid"))  # type: ignore[misc]
        .order_by("date", "id")
        .values(
            "id",
            "number",
            "date",
            "invoice_ref",
            "pay_state",
            "rates_include_vat",
            "bill_total",
            "payable",
            "paid",
        )[: max(limit, 0) + 1]
    )
    rows = list(qs)
    more = len(rows) > limit
    out = []
    for r in rows[:limit]:
        out.append(
            {
                "id": r["id"],
                "number": r["number"],
                "date": r["date"],
                "invoice_ref": r["invoice_ref"],
                "pay_state": r["pay_state"],
                "rates_include_vat": r["rates_include_vat"],
                "bill_total_missing": not r["rates_include_vat"] and r["bill_total"] is None,
                "total": r["payable"],
                "paid": r["paid"],
                "due": rules.due(r["payable"], r["paid"]),
            }
        )
    return DuePurchases(rows=out, more=more)


def supplier_due_with_cost(supplier_id: int) -> Decimal:
    """What all the supplier's live purchases with something due still owe (the Due card's
    set: untracked purchases are not counted). One query."""
    return due_sum_with_cost(supplier_id=supplier_id)


@dataclass(frozen=True)
class CreditPart:
    """The unplaced part of one live supplier payment: `free` = amount - its live allocations."""

    payment_id: int
    paid_on: date
    method: str
    reference: str
    amount: Decimal
    free: Decimal


def _live_allocated() -> Coalesce:
    rows = (
        PurchasePayment.objects.filter(supplier_payment_id=OuterRef("pk"), voided_at__isnull=True)
        .order_by()
        .values("supplier_payment_id")
        .annotate(t=Sum("amount", output_field=_MONEY))
        .values("t")
    )
    return Coalesce(Subquery(rows, output_field=_MONEY), _ZERO, output_field=_MONEY)


def credit_parts_with_cost(supplier_id: int) -> list[CreditPart]:
    """The live supplier payments that still hold credit, oldest first (paid_on, id): the order
    credit is placed on a new purchase. One query. For a correct answer under concurrency the
    caller holds the Supplier row lock (see services.supplier_payments.locked_credit_parts)."""
    rows = (
        SupplierPayment.objects.filter(supplier_id=supplier_id, voided_at__isnull=True)
        .annotate(allocated=_live_allocated())
        .filter(amount__gt=F("allocated"))
        .order_by("paid_on", "id")
        .values("id", "paid_on", "method", "reference", "amount", "allocated")
    )
    return [
        CreditPart(
            payment_id=r["id"],
            paid_on=r["paid_on"],
            method=r["method"],
            reference=r["reference"],
            amount=r["amount"],
            free=r["amount"] - r["allocated"],
        )
        for r in rows
    ]


_NET_CREDIT_SQL = """
SELECT
  COALESCE((SELECT SUM(h.amount) FROM stock_supplierpayment h
            WHERE h.supplier_id = %(sid)s AND h.voided_at IS NULL
              AND (%(skip)s::bigint IS NULL OR h.id <> %(skip)s::bigint)), 0)
  - COALESCE((SELECT SUM(pp.amount) FROM stock_purchasepayment pp
              JOIN stock_supplierpayment h ON h.id = pp.supplier_payment_id
              WHERE h.supplier_id = %(sid)s AND h.voided_at IS NULL AND pp.voided_at IS NULL
                AND (%(skip)s::bigint IS NULL OR h.id <> %(skip)s::bigint)), 0)
  - COALESCE((SELECT SUM(r.amount) FROM stock_supplierrefund r
              WHERE r.supplier_id = %(sid)s AND r.voided_at IS NULL), 0)
"""


def supplier_credit_with_cost(supplier_id: int, *, excluding_header: int | None = None) -> Decimal:
    """The supplier's NET credit (plan-021): sum of live headers - sum of their live allocations -
    sum of live refunds, in ONE statement (the pills, the purchase form, `place_credit`,
    `add_refund`). `excluding_header` drops that header and its allocations from the sum: what the
    credit would be if that header were voided (it can be < 0 when a refund needs it). For a
    correct answer under concurrency the caller holds the Supplier row lock."""
    with connection.cursor() as cur:
        cur.execute(_NET_CREDIT_SQL, {"sid": supplier_id, "skip": excluding_header})
        (value,) = cur.fetchone()
    return Decimal(value).quantize(_ZERO)


_BALANCES_CREDIT_SQL = """
SELECT s.id,
  COALESCE(h.t, 0) - COALESCE(a.t, 0) - COALESCE(r.t, 0)
FROM stock_supplier s
LEFT JOIN (SELECT supplier_id, SUM(amount) AS t FROM stock_supplierpayment
           WHERE voided_at IS NULL GROUP BY supplier_id) h ON h.supplier_id = s.id
LEFT JOIN (SELECT sp.supplier_id, SUM(pp.amount) AS t FROM stock_purchasepayment pp
           JOIN stock_supplierpayment sp ON sp.id = pp.supplier_payment_id
           WHERE sp.voided_at IS NULL AND pp.voided_at IS NULL
           GROUP BY sp.supplier_id) a ON a.supplier_id = s.id
LEFT JOIN (SELECT supplier_id, SUM(amount) AS t FROM stock_supplierrefund
           WHERE voided_at IS NULL GROUP BY supplier_id) r ON r.supplier_id = s.id
WHERE (%(all)s OR s.id = ANY(%(ids)s::bigint[]))
"""


def supplier_balances_with_cost(
    ids: Collection[int] | None = None,
) -> dict[int, tuple[Decimal, Decimal]]:
    """`{supplier_id: (due, net credit)}` for many suppliers (all of them when `ids` is None) in
    two grouped queries. The same numbers as `supplier_due_with_cost` and
    `supplier_credit_with_cost` give one by one (the supplier list and its cards). Owner only."""
    wanted = None if ids is None else list(ids)
    if wanted is not None and not wanted:
        return {}
    purchases = Purchase.objects.filter(supplier_id__isnull=False)
    if wanted is not None:
        purchases = purchases.filter(supplier_id__in=wanted)
    due_rows = (
        with_money(purchases.filter(DUE))
        .order_by()
        .values("supplier_id")
        .annotate(
            d=Sum(
                Greatest(F("payable") - F("paid"), _ZERO, output_field=_MONEY), output_field=_MONEY
            )
        )
        .values_list("supplier_id", "d")
    )
    dues = {sid: Decimal(d or 0).quantize(_ZERO) for sid, d in due_rows}
    out: dict[int, tuple[Decimal, Decimal]] = {}
    with connection.cursor() as cur:
        cur.execute(_BALANCES_CREDIT_SQL, {"all": wanted is None, "ids": wanted or []})
        for sid, credit in cur.fetchall():
            out[sid] = (dues.get(sid, _ZERO), Decimal(credit).quantize(_ZERO))
    return out


def live_refunds_with_cost(supplier_id: int) -> Decimal:
    """Sum of the supplier's live refunds (cash the supplier paid back). One query."""
    return SupplierRefund.objects.filter(supplier_id=supplier_id, voided_at__isnull=True).aggregate(
        t=Coalesce(Sum("amount"), _ZERO, output_field=_MONEY)
    )["t"]


# ---- history ------------------------------------------------------------------------------------


def _sort_key(entry: dict[str, Any]) -> tuple[date, datetime, int, int]:
    return (
        entry["paid_on"],
        entry["created_at"],
        1 if entry["kind"] == "supplier" else 0,
        entry["id"],
    )


def supplier_history_with_cost(supplier_id: int, limit: int = 200) -> list[dict[str, Any]]:
    """The supplier's payments, newest first (paid_on, then entry time), voided ones included and
    marked (`voided_at` set). Four queries. Every entry has `kind`, `id`, `paid_on`, `method`,
    `method_label`, `reference`, `amount`, `created_at`, `author`, `voided_at`, `void_reason`,
    `voided_by_name` and:
    - `kind == "supplier"` (a supplier payment): `origin`, `return_id` / `return_number` (set on a
      return's credit header, plan-021), `credit_now` (amount minus its live
      allocations, 0 when voided), `allocations` = [{payment_id, purchase_id, number, amount,
      voided}] by purchase number, and `purchase_count` (live allocations);
    - `kind == "single"` (a plan-018 payment on one purchase, "Paid now" included): `purchase_id`,
      `number`. An allocation is never a "single" entry;
    - `kind == "refund"` (cash the supplier paid back, plan-021): the common fields only."""
    headers = list(
        SupplierPayment.objects.filter(supplier_id=supplier_id)
        .order_by("-paid_on", "-created_at", "-id")
        .values(
            "id",
            "paid_on",
            "method",
            "reference",
            "amount",
            "origin",
            "created_at",
            "voided_at",
            "void_reason",
            return_id=F("purchase_return_id"),
            return_number=F("purchase_return__number"),
            author=person_name("created_by"),
            voided_by_name=person_name("voided_by"),
        )[:limit]
    )
    allocs: dict[int, list[dict[str, Any]]] = {}
    if headers:
        for a in (
            PurchasePayment.objects.filter(supplier_payment_id__in=[h["id"] for h in headers])
            .order_by("purchase__number", "id")
            .values("supplier_payment_id", "purchase_id", "amount", "voided_at")
            .annotate(payment_id=F("id"), number=F("purchase__number"))
        ):
            allocs.setdefault(a["supplier_payment_id"], []).append(
                {
                    "payment_id": a["payment_id"],
                    "purchase_id": a["purchase_id"],
                    "number": a["number"],
                    "amount": a["amount"],
                    "voided": a["voided_at"] is not None,
                }
            )
    entries: list[dict[str, Any]] = []
    for h in headers:
        rows = allocs.get(h["id"], [])
        live = [a for a in rows if not a["voided"]]
        placed = sum((a["amount"] for a in live), _ZERO)
        entries.append(
            {
                **h,
                "kind": "supplier",
                "method_label": str(SupplierPayMethod(h["method"]).label),
                "allocations": rows,
                "purchase_count": len(live),
                "credit_now": _ZERO if h["voided_at"] is not None else h["amount"] - placed,
            }
        )
    singles = (
        PurchasePayment.objects.filter(
            purchase__supplier_id=supplier_id, supplier_payment__isnull=True
        )
        .order_by("-paid_on", "-created_at", "-id")
        .values(
            "id",
            "purchase_id",
            "paid_on",
            "method",
            "reference",
            "amount",
            "created_at",
            "voided_at",
            "void_reason",
            number=F("purchase__number"),
            author=person_name("created_by"),
            voided_by_name=person_name("voided_by"),
        )[:limit]
    )
    for s in singles:
        entries.append(
            {**s, "kind": "single", "method_label": str(SupplierPayMethod(s["method"]).label)}
        )
    refunds = (
        SupplierRefund.objects.filter(supplier_id=supplier_id)
        .order_by("-paid_on", "-created_at", "-id")
        .values(
            "id",
            "paid_on",
            "method",
            "reference",
            "amount",
            "created_at",
            "voided_at",
            "void_reason",
            author=person_name("created_by"),
            voided_by_name=person_name("voided_by"),
        )[:limit]
    )
    for r in refunds:
        entries.append(
            {**r, "kind": "refund", "method_label": str(SupplierPayMethod(r["method"]).label)}
        )
    entries.sort(key=_sort_key, reverse=True)
    return entries[:limit]


def supplier_refund_with_cost(supplier_id: int, refund_id: int) -> dict[str, Any] | None:
    """One refund of that supplier (None for another supplier's) for its void page: the fields
    plus `method_label`, `author` and `voided_by_name`."""
    row = (
        SupplierRefund.objects.filter(pk=refund_id, supplier_id=supplier_id)
        .values(
            "id",
            "supplier_id",
            "paid_on",
            "method",
            "reference",
            "amount",
            "created_at",
            "voided_at",
            "void_reason",
            author=person_name("created_by"),
            voided_by_name=person_name("voided_by"),
        )
        .first()
    )
    if row is None:
        return None
    return {**row, "method_label": str(SupplierPayMethod(row["method"]).label)}


def legacy_credit_notes_with_cost(supplier_id: int, limit: int = 50) -> list[dict[str, Any]]:
    """The old `SupplierCredit` notes (made before plan-021, read-only): newest first, at most
    `limit`, each {id, amount, note, created_at, author}. Not ledger entries. One query."""
    rows = (
        SupplierCredit.objects.filter(supplier_id=supplier_id)
        .order_by("-created_at", "-id")
        .values("id", "amount", "note", "created_at", author=person_name("created_by"))[:limit]
    )
    return [dict(r) for r in rows]


def supplier_payment_with_cost(supplier_id: int, payment_id: int) -> dict[str, Any] | None:
    """One supplier payment of that supplier (None for another supplier's, never shown through
    this one), for its void page: the header fields, `method_label`, `source_number` (the purchase
    an "overpaid" header was cut from), `credit_now` (0 when voided) and `allocations` = the LIVE
    parts [{purchase_id, number, amount}] by purchase number: what a void makes due again. Two
    queries."""
    row = (
        SupplierPayment.objects.filter(pk=payment_id, supplier_id=supplier_id)
        .values(
            "id",
            "supplier_id",
            "paid_on",
            "method",
            "reference",
            "amount",
            "origin",
            "voided_at",
            "void_reason",
            source_number=F("source_purchase__number"),
            return_id=F("purchase_return_id"),
            return_number=F("purchase_return__number"),
        )
        .first()
    )
    if row is None:
        return None
    parts = list(
        PurchasePayment.objects.filter(supplier_payment_id=payment_id, voided_at__isnull=True)
        .order_by("purchase__number", "id")
        .values("purchase_id", "amount", number=F("purchase__number"))
    )
    placed = sum((a["amount"] for a in parts), _ZERO)
    return {
        **row,
        "method_label": str(SupplierPayMethod(row["method"]).label),
        "allocations": parts,
        "credit_now": _ZERO if row["voided_at"] is not None else row["amount"] - placed,
    }


# ---- the purchase page ---------------------------------------------------------------------------


def purchase_allocations_with_cost(purchase_id: int) -> Rows:
    """Owner: the parts of supplier payments on this purchase, newest first, voided ones included:
    {payment_id, supplier_payment_id, supplier_id (of the header: the purchase's own supplier may
    have been removed since), amount, paid_on, voided_at, total (the header's amount),
    purchase_count (live allocations of that header), origin and return_id / return_number (the
    return that made the header, else None)}. For "Part of supplier payment of
    dd/mm/yyyy (€total, n purchases)". One query."""
    siblings = (
        PurchasePayment.objects.filter(
            supplier_payment_id=OuterRef("supplier_payment_id"), voided_at__isnull=True
        )
        .order_by()
        .values("supplier_payment_id")
        .annotate(n=Count("id"))
        .values("n")
    )
    return (
        PurchasePayment.objects.filter(purchase_id=purchase_id, supplier_payment__isnull=False)
        .order_by("-paid_on", "-id")
        .values(
            "amount",
            "paid_on",
            "voided_at",
            "supplier_payment_id",
            payment_id=F("id"),
            supplier_id=F("supplier_payment__supplier_id"),  # the HEADER's supplier
            total=F("supplier_payment__amount"),
            origin=F("supplier_payment__origin"),
            return_id=F("supplier_payment__purchase_return_id"),
            return_number=F("supplier_payment__purchase_return__number"),
            purchase_count=Coalesce(Subquery(siblings), 0),
        )
    )


def allocation_ids(purchase_id: int) -> set[int]:
    """Ids of the purchase's payment rows that are parts of a supplier payment (live or voided).
    No money, so staff pages may use it to hide the Void link and to say "Part of a supplier
    payment"."""
    return set(
        PurchasePayment.objects.filter(
            purchase_id=purchase_id, supplier_payment__isnull=False
        ).values_list("id", flat=True)
    )


def credit_used_with_cost(purchase_id: int) -> tuple[Decimal, Decimal]:
    """(credit used, still due) of a purchase, read from its STORED allocations, so a replayed
    save shows the message of the first save even when the supplier's credit changed since.
    Two queries. The viewer must pass can_see_purchase_costs (the author inside the window)."""
    used = PurchasePayment.objects.filter(
        purchase_id=purchase_id, supplier_payment__isnull=False, voided_at__isnull=True
    ).aggregate(t=Coalesce(Sum("amount"), _ZERO, output_field=_MONEY))["t"]
    return used, pay_summary_with_cost([purchase_id])[purchase_id]["due"]


def has_live_payment(purchase_id: int) -> bool:
    """Whether the purchase holds any live payment row (single or allocation): the supplier of
    such a purchase cannot change."""
    return PurchasePayment.objects.filter(purchase_id=purchase_id, voided_at__isnull=True).exists()


def has_live_return(purchase_id: int) -> bool:
    """Whether a live purchase return has a line on a lot of this purchase: its supplier cannot
    change (plan-021)."""
    return PurchaseReturnLine.objects.filter(
        lot__purchase_line__purchase_id=purchase_id, purchase_return__voided_at__isnull=True
    ).exists()


__all__ = [
    "DUE_LIST_LIMIT",
    "CreditPart",
    "DuePurchases",
    "allocation_ids",
    "credit_parts_with_cost",
    "credit_used_with_cost",
    "due_purchases_with_cost",
    "has_live_payment",
    "has_live_return",
    "legacy_credit_notes_with_cost",
    "live_refunds_with_cost",
    "purchase_allocations_with_cost",
    "supplier_balances_with_cost",
    "supplier_credit_with_cost",
    "supplier_due_with_cost",
    "supplier_history_with_cost",
    "supplier_payment_with_cost",
    "supplier_refund_with_cost",
]
