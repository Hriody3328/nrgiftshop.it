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
        check_reservations,
    ):
        register_check(fn)
