"""Open / closed registry of stock consistency checks (plan-005 adds the reservation check).

Each check is one function returning human-readable problems ([] = clean). The scheduled job
(Build B) calls `run_checks()` and alerts the owners.
"""

from collections.abc import Callable

from django.db import connection

Check = Callable[[], list[str]]

_checks: list[Check] = []


def register_check(fn: Check) -> None:
    if fn not in _checks:
        _checks.append(fn)


def run_checks() -> list[str]:
    problems: list[str] = []
    for fn in list(_checks):
        problems.extend(fn())
    return problems


def registered_checks() -> list[Check]:
    """For tests: snapshot (copy) of the registry."""
    return list(_checks)


def restore_checks(saved: list[Check]) -> None:
    """For tests."""
    _checks[:] = saved


# ---- default checks (registered in StockConfig.ready) ------------------------------
# Each is ONE SQL statement, so it reads a single snapshot and cannot report a false drift because
# a sale committed between two queries. Messages carry ids and quantities only (never a cost).
MAX_ROWS = 20  # per check; the alert shows even fewer

_VARIANT_SQL = """
WITH vs AS (SELECT variant_id, on_hand, damaged FROM stock_variantstock),
lots AS (SELECT variant_id, SUM(qty_left)::bigint AS q FROM stock_stocklot GROUP BY variant_id),
dls AS (SELECT variant_id, SUM(qty_left)::bigint AS q FROM stock_damagedlot GROUP BY variant_id),
mv AS (
    SELECT variant_id, SUM(on_hand_delta)::bigint AS oh, SUM(damaged_delta)::bigint AS dm
    FROM stock_stockmovement GROUP BY variant_id
),
ids AS (
    SELECT variant_id FROM vs UNION SELECT variant_id FROM lots
    UNION SELECT variant_id FROM dls UNION SELECT variant_id FROM mv
),
rows AS (
    SELECT ids.variant_id,
           COALESCE(vs.on_hand, 0) AS on_hand, COALESCE(vs.damaged, 0) AS damaged,
           COALESCE(lots.q, 0) AS lots, COALESCE(dls.q, 0) AS dls,
           COALESCE(mv.oh, 0) AS mv_oh, COALESCE(mv.dm, 0) AS mv_dm
    FROM ids
    LEFT JOIN vs USING (variant_id) LEFT JOIN lots USING (variant_id)
    LEFT JOIN dls USING (variant_id) LEFT JOIN mv USING (variant_id)
)
SELECT variant_id, on_hand, lots, mv_oh, damaged, dls, mv_dm FROM rows
WHERE on_hand <> lots OR on_hand <> mv_oh OR damaged <> dls OR damaged <> mv_dm
ORDER BY variant_id LIMIT %s
"""

_LOT_SQL = """
WITH lm AS (
    SELECT lot_id, SUM(on_hand_delta)::bigint AS s FROM stock_stockmovement
    WHERE lot_id IS NOT NULL GROUP BY lot_id
),
dm AS (
    SELECT damaged_lot_id, SUM(damaged_delta)::bigint AS s FROM stock_stockmovement
    WHERE damaged_lot_id IS NOT NULL GROUP BY damaged_lot_id
)
SELECT kind, id, qty_left, moved FROM (
    SELECT 'lot' AS kind, l.id, l.qty_left::bigint AS qty_left, COALESCE(lm.s, 0) AS moved
    FROM stock_stocklot l LEFT JOIN lm ON lm.lot_id = l.id
    UNION ALL
    SELECT 'damaged lot', d.id, d.qty_left::bigint, COALESCE(dm.s, 0)
    FROM stock_damagedlot d LEFT JOIN dm ON dm.damaged_lot_id = d.id
) t
WHERE qty_left <> moved
ORDER BY kind, id LIMIT %s
"""

_PURCHASE_SQL = """
SELECT ln.id, l.id AS lot_id FROM stock_purchaseline ln
JOIN stock_purchase p ON p.id = ln.purchase_id
LEFT JOIN stock_stocklot l ON l.purchase_line_id = ln.id
WHERE l.id IS NULL
   OR (l.voided_at IS NULL) <> (ln.voided_at IS NULL)
   OR (ln.voided_at IS NULL AND (
        l.qty_in <> ln.qty
        OR l.unit_cost <> ln.unit_cost
        OR l.received_on <> p.date
        OR l.cost_includes_vat <> p.rates_include_vat
   ))
ORDER BY ln.id LIMIT %s
"""


_RESERVED_SQL = """
WITH res AS (
    SELECT variant_id, SUM(qty)::bigint AS q FROM stock_stockreservation
    WHERE status = 'active' GROUP BY variant_id
),
ids AS (SELECT variant_id FROM stock_variantstock UNION SELECT variant_id FROM res)
SELECT ids.variant_id, COALESCE(vs.reserved, 0), COALESCE(res.q, 0)
FROM ids
LEFT JOIN stock_variantstock vs USING (variant_id) LEFT JOIN res USING (variant_id)
WHERE COALESCE(vs.reserved, 0) <> COALESCE(res.q, 0)
ORDER BY ids.variant_id LIMIT %s
"""


# plan-018: the stored payment state of a live purchase equals what its lines, bill total and
# payments give (rules.pay_state). Voided purchases keep the state they had at the void.
_PAY_STATE_SQL = """
WITH m AS (
    SELECT p.id, p.pay_state,
           COALESCE(p.bill_total, COALESCE((
               SELECT SUM(ln.qty * ln.unit_cost) FROM stock_purchaseline ln
               WHERE ln.purchase_id = p.id AND ln.voided_at IS NULL), 0)) AS payable,
           COALESCE((
               SELECT SUM(pp.amount) FROM stock_purchasepayment pp
               WHERE pp.purchase_id = p.id AND pp.voided_at IS NULL), 0) AS paid,
           EXISTS (SELECT 1 FROM stock_purchasepayment pp WHERE pp.purchase_id = p.id) AS any_row
    FROM stock_purchase p
    WHERE p.voided_at IS NULL
),
s AS (
    SELECT id, pay_state,
           CASE WHEN pay_state = 'untracked' AND NOT any_row THEN 'untracked'
                WHEN paid >= payable THEN 'paid'
                WHEN paid > 0 THEN 'partial'
                ELSE 'unpaid' END AS expected
    FROM m
)
SELECT id, pay_state, expected FROM s WHERE pay_state <> expected ORDER BY id LIMIT %s
"""


# plan-021: every purchase return has exactly one matching credit header and at least one line, and
# a supplier's live refunds never exceed its credit (live headers minus their live allocations).
_RETURN_CREDIT_SQL = """
SELECT 'return' AS kind, r.id AS ref FROM stock_purchasereturn r
LEFT JOIN stock_supplierpayment h ON h.purchase_return_id = r.id
WHERE h.id IS NULL
   OR h.origin <> 'return'
   OR h.method <> 'return_credit'
   OR h.supplier_id <> r.supplier_id
   OR h.amount <> r.credit_total
   OR h.paid_on <> r.date
   OR h.reference <> r.number
   OR (h.voided_at IS NULL) <> (r.voided_at IS NULL)
   OR NOT EXISTS (SELECT 1 FROM stock_purchasereturnline rl WHERE rl.purchase_return_id = r.id)
   OR EXISTS (
        SELECT 1 FROM stock_purchasereturnline rl WHERE rl.purchase_return_id = r.id AND (
            COALESCE((SELECT SUM(m.on_hand_delta) FROM stock_stockmovement m
                WHERE m.purchase_return_line_id = rl.id AND m.kind = 'supplier_return'), 0)
                <> -rl.qty
            OR COALESCE((SELECT SUM(m.on_hand_delta) FROM stock_stockmovement m
                WHERE m.purchase_return_line_id = rl.id AND m.kind = 'return_void'), 0)
                <> CASE WHEN r.voided_at IS NULL THEN 0 ELSE rl.qty END
            OR EXISTS (SELECT 1 FROM stock_stockmovement m
                WHERE m.purchase_return_line_id = rl.id
                  AND (m.lot_id IS DISTINCT FROM rl.lot_id OR m.variant_id <> rl.variant_id))))
UNION ALL
SELECT 'supplier', s.supplier_id FROM (
    SELECT rf.supplier_id, SUM(rf.amount) AS refunded FROM stock_supplierrefund rf
    WHERE rf.voided_at IS NULL GROUP BY rf.supplier_id
) s
WHERE s.refunded > COALESCE((
    SELECT SUM(h.amount - COALESCE((
        SELECT SUM(pp.amount) FROM stock_purchasepayment pp
        WHERE pp.supplier_payment_id = h.id AND pp.voided_at IS NULL), 0))
    FROM stock_supplierpayment h
    WHERE h.supplier_id = s.supplier_id AND h.voided_at IS NULL), 0)
ORDER BY 1, 2 LIMIT %s
"""


# plan-012: each damaged lot that came from a customer has exactly one return_damaged movement of
# its quantity, and each line lot's returned_qty equals its customer return movements.
_CUSTOMER_RETURN_SQL = """
WITH moved AS (
    SELECT order_line_id, lot_id,
           SUM(CASE kind WHEN 'customer_return' THEN on_hand_delta
                         ELSE damaged_delta END)::bigint AS q
    FROM stock_stockmovement
    WHERE kind IN ('customer_return', 'return_damaged')
    GROUP BY order_line_id, lot_id
)
SELECT 'damaged' AS kind, d.id AS ref, d.lot_id FROM stock_damagedlot d
LEFT JOIN stock_stockmovement m ON m.damaged_lot_id = d.id AND m.kind = 'return_damaged'
WHERE d.source = 'return'
GROUP BY d.id, d.lot_id, d.qty_in
HAVING count(m.id) <> 1 OR COALESCE(SUM(m.damaged_delta), 0) <> d.qty_in
UNION ALL
SELECT 'line', COALESCE(o.order_line_id, moved.order_line_id), COALESCE(o.lot_id, moved.lot_id)
FROM stock_orderlinelot o
FULL JOIN moved ON moved.order_line_id = o.order_line_id AND moved.lot_id = o.lot_id
WHERE COALESCE(o.returned_qty, 0) <> COALESCE(moved.q, 0)
ORDER BY 1, 2, 3 LIMIT %s
"""


def _rows(sql: str) -> list[tuple]:
    with connection.cursor() as cur:
        cur.execute(sql, [MAX_ROWS])
        return cur.fetchall()


def check_variant_counters() -> list[str]:
    """Per variant: on_hand = sum of lots = sum of movement deltas; same for damaged."""
    return [
        f"Variant #{v}: on_hand {oh} vs lots {lots} vs movements {mv_oh}; "
        f"damaged {dm} vs damaged lots {dls} vs movements {mv_dm}"
        for v, oh, lots, mv_oh, dm, dls, mv_dm in _rows(_VARIANT_SQL)
    ]


def check_lot_movements() -> list[str]:
    """Per lot and per damaged lot: qty_left = sum of its movement deltas."""
    return [
        f"{kind.capitalize()} #{pk}: qty_left {left} vs movements {moved}"
        for kind, pk, left, moved in _rows(_LOT_SQL)
    ]


def check_purchase_lots() -> list[str]:
    """Purchase lots equal their lines (qty, rate, date, IVA mode, voided together)."""
    return [
        f"Purchase line #{line}: " + ("has no lot" if lot is None else f"differs from lot #{lot}")
        for line, lot in _rows(_PURCHASE_SQL)
    ]


def check_purchase_pay_state() -> list[str]:
    """The stored payment state of each live purchase matches its lines and payments (plan-018).
    States only, never an amount."""
    return [
        f"Purchase #{pid}: payment state {state}, expected {expected}"
        for pid, state, expected in _rows(_PAY_STATE_SQL)
    ]


def check_return_credit() -> list[str]:
    """Each purchase return matches its credit header and has lines whose stock
    movements match; no supplier has refunded more
    than its credit (plan-021). Ids only, never an amount."""
    return [
        f"Purchase return #{ref}: its credit header or lines do not match"
        if kind == "return"
        else f"Supplier #{ref}: refunds are more than its credit"
        for kind, ref in _rows(_RETURN_CREDIT_SQL)
    ]


def check_customer_returns() -> list[str]:
    """Damaged lots from customer returns match their movement, and what each line lot says was
    returned matches the return movements (plan-012). Ids only."""
    return [
        f"Damaged lot #{ref}: does not match its customer return movement"
        if kind == "damaged"
        else f"Order line #{ref}, lot #{lot}: returned units differ from the return movements"
        for kind, ref, lot in _rows(_CUSTOMER_RETURN_SQL)
    ]


def check_reservations() -> list[str]:
    """Per variant: reserved = sum of the active reservations (the deferred trigger is the
    primary guard; this catches a trigger that was ever disabled)."""
    return [
        f"Variant #{v}: reserved {reserved} vs active reservations {active}"
        for v, reserved, active in _rows(_RESERVED_SQL)
    ]


def register_default_checks() -> None:
    for fn in (
        check_variant_counters,
        check_lot_movements,
        check_purchase_lots,
        check_purchase_pay_state,
        check_return_credit,
        check_customer_returns,
        check_reservations,
    ):
        register_check(fn)
