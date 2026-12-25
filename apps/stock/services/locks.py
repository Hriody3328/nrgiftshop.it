"""Row locks of the stock domain. Global lock order (written into plan-005 too):

1. one document row (Order, or Purchase, or none)
2. VariantStock rows, ascending variant_id, through ONE `lock_stock()` call per transaction
3. StockLot rows of those variants, (variant_id, received_on, id): only in fifo.py / edit services
4. DamagedLot rows, ascending id
5. provider rows (offers, coupons)

A customer return (plan-012) takes, after the Order: the return, its lines, its refund parts, the
payments and refund attempts, then `lock_stock`, the StockLots in one query, the OrderLineLots by
id and inserts DamagedLots (`customer_returns.take_back`).

A lot is never locked without its VariantStock lock. No transaction locks a Variant row FOR UPDATE
and then takes stock locks (price code uses `select_for_update(no_key=True)`).
"""

from collections.abc import Iterable
from typing import Any

from django.db import connection

from ..errors import LockOrderError, ValidationFailed
from ..models import VariantStock

_STATE_ATTR = "_stock_lock_state"


def _transaction_token() -> tuple[str, Any] | None:
    """Identity of the real transaction (or of the first block inside a TestCase wrapper).

    An `Atomic` object is NOT an identity: `@transaction.atomic` used as a bare decorator reuses
    one instance for every call, in every thread. The token is read from the database (the xid
    of a real transaction) or from the savepoint id (unique per entry) instead.
    """
    blocks = list(connection.atomic_blocks)
    for index, block in enumerate(blocks):
        if getattr(block, "_from_testcase", False):
            continue
        if index == 0:  # a real transaction: its xid
            with connection.cursor() as cur:
                cur.execute("SELECT pg_current_xact_id()::text")
                return ("xid", cur.fetchone()[0])
        savepoint = connection.savepoint_ids[index - 1]
        return ("sp", savepoint) if savepoint else ("block", id(block))
    return None


def _guard(ids: list[int]) -> None:
    """Refuse a later call that asks for an unheld id lower than the highest held id.

    The held ids live on the (per-thread) connection and are reset when the transaction changes.
    """
    token = _transaction_token()
    if token is None:
        return
    state = getattr(connection, _STATE_ATTR, None)
    held: set[int] = state[1] if state is not None and state[0] == token else set()
    new = [i for i in ids if i not in held]
    if held and new and min(new) < max(held):
        raise LockOrderError(
            f"lock_stock({new}) after locking {sorted(held)}: take every id in one call, "
            "or in ascending order across calls"
        )
    setattr(connection, _STATE_ATTR, (token, held | set(ids)))


def lock_stock(variant_ids: Iterable[int]) -> dict[int, VariantStock]:
    """Lock the VariantStock rows of these variants (created when missing), in id order.

    Must run inside `transaction.atomic()`; one call per transaction with the full id set. A
    variant that does not exist (or is being deleted) raises ValidationFailed({"variant": ...}).
    """
    if not connection.in_atomic_block:
        raise RuntimeError("lock_stock needs an open transaction")
    ids = sorted({int(i) for i in variant_ids})
    if not ids:
        raise ValueError("lock_stock needs at least one variant id")
    _guard(ids)
    with connection.cursor() as cur:
        # 1. missing rows first, in id order (only for variants that exist)
        cur.execute(
            "INSERT INTO stock_variantstock (variant_id, on_hand, reserved, damaged, updated_at) "
            "SELECT v.id, 0, 0, 0, now() FROM catalogue_variant v WHERE v.id = ANY(%s) "
            "ORDER BY v.id ON CONFLICT (variant_id) DO NOTHING",
            [ids],
        )
    # 2. lock the counter rows (own table only, never a join)
    rows = {
        row.variant_id: row
        for row in VariantStock.objects.select_for_update(of=("self",))
        .filter(variant_id__in=ids)
        .order_by("variant_id")
    }
    with connection.cursor() as cur:
        # 3. new statement: waits for an in-flight delete, then sees it gone; takes the KEY SHARE
        # locks that the deferred FK checks need, in id order, before anything is written
        cur.execute(
            "SELECT id FROM catalogue_variant WHERE id = ANY(%s) ORDER BY id FOR KEY SHARE",
            [ids],
        )
        alive = {r[0] for r in cur.fetchall()}
    missing = [i for i in ids if i not in rows or i not in alive]
    if missing:
        raise ValidationFailed(
            "A product was deleted.",
            errors={"variant": ["A product in this request no longer exists."]},
        )
    return rows
