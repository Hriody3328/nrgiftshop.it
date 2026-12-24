"""Stock consistency check for offers (plan-010 OF21), registered with `apps.stock.checks`.

ONE SQL statement (a single snapshot, so a sale that commits between two queries cannot show a
false drift). Messages carry ids and quantities only.
"""

from django.db import connection

from apps.stock.checks import register_check

MAX_ROWS = 20

_COUNTERS_SQL = """
SELECT l.id, l.reserved_qty, COALESCE(u.reserved, 0), l.sold_qty, COALESCE(u.consumed, 0)
FROM marketing_offerline l
LEFT JOIN (
    SELECT offer_line_id,
           SUM(qty) FILTER (WHERE state = 'reserved')::bigint AS reserved,
           SUM(qty) FILTER (WHERE state = 'consumed')::bigint AS consumed
    FROM marketing_offeruse GROUP BY offer_line_id
) u ON u.offer_line_id = l.id
WHERE l.reserved_qty <> COALESCE(u.reserved, 0) OR l.sold_qty <> COALESCE(u.consumed, 0)
ORDER BY l.id LIMIT %s
"""

# OF6 / A13: a line never starts before its offer and always ends with it.
_WINDOW_SQL = """
SELECT l.id, l.offer_id FROM marketing_offerline l
JOIN marketing_offer o ON o.id = l.offer_id
WHERE l.starts_at < o.starts_at OR l.ends_at <> o.ends_at
ORDER BY l.id LIMIT %s
"""


def _rows(sql: str) -> list[tuple]:
    with connection.cursor() as cur:
        cur.execute(sql, [MAX_ROWS])
        return cur.fetchall()


def check_offer_counters() -> list[str]:
    """Per offer line: `reserved_qty` = sum of the reserved uses, `sold_qty` = sum of the
    consumed uses."""
    return [
        f"Offer line #{line}: reserved {reserved} vs reserved uses {r_uses}; "
        f"sold {sold} vs consumed uses {s_uses}"
        for line, reserved, r_uses, sold, s_uses in _rows(_COUNTERS_SQL)
    ]


def check_offer_windows() -> list[str]:
    return [
        f"Offer line #{line}: window differs from offer #{offer}"
        for line, offer in _rows(_WINDOW_SQL)
    ]


def register_offer_checks() -> None:
    register_check(check_offer_counters)
    register_check(check_offer_windows)
