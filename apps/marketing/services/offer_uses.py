"""Offer-qty reservation (plan-010 OF15-OF18, A11, A12, A14), called by `OfferProvider`.

`reserve` runs inside `place_order` / the counter sale at lock step 5 (after stock): it locks the
`OfferLine` rows by pk, reads the clock AFTER the lock, re-checks window / left / max per order /
stamp and inserts one reserved `OfferUse` per offer part. `release` and `consume` lock the same
rows in the same order, so they cannot deadlock with a placement. Counters change only here and in
`services/offers.py` (never `updated_at`: a purchase must not invalidate other shoppers' carts).
"""

import logging
from collections import defaultdict
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.orders.errors import Msg, OfferChanged
from apps.orders.pricing import Quote

from ..offer_models import Offer, OfferLine, OfferUse, OfferUseState

logger = logging.getLogger(__name__)


def _lock_lines(ids: set[int]) -> dict[int, OfferLine]:
    """The one locking SELECT: only the OfferLine rows, by pk (never the Offer row)."""
    rows = OfferLine.objects.select_for_update().filter(pk__in=ids).order_by("pk")
    return {line.pk: line for line in rows}


def _changed(reason: str) -> OfferChanged:
    text = (
        gettext_noop("The offer has ended, price updated.")
        if reason == "ended"
        else gettext_noop("The offer has changed, prices updated.")
    )
    return OfferChanged(Msg(text), reason=reason)


def reserve(order: Any, quote: Quote) -> None:
    """OF15 + OF16. No offer part on the quote: nothing to do (0 queries). Any failure raises
    `OfferChanged(reason=...)` and the caller's transaction rolls back (nothing is created)."""
    if not quote.offers:
        return
    rows = list(order.lines.order_by("position"))
    pairs = list(zip(rows, quote.lines, strict=True))  # OF16 / A14: same length or it is a bug
    parts: list[tuple[Any, Any]] = []
    for row, ql in pairs:
        if (row.variant_id, row.qty, row.unit_price) != (ql.variant_id, ql.qty, ql.unit_price):
            raise RuntimeError("order line does not match its quote line")
        if ql.on_offer != (ql.offer_line_id is not None):
            raise RuntimeError("an offer part must carry its offer line id, and only it")
        if ql.on_offer:
            parts.append((row, ql))
    if not parts:
        raise RuntimeError("the quote lists offers but has no offer part")
    stamps = {line_id: stamp for line_id, _qty, _price, stamp in quote.offers}
    per_line: dict[int, int] = defaultdict(int)
    for _row, ql in parts:
        per_line[ql.offer_line_id] += ql.qty
    locked = _lock_lines(set(per_line))
    now = timezone.now()  # one clock, read after the lock (A11)
    maxima = dict(
        Offer.objects.filter(pk__in={line.offer_id for line in locked.values()}).values_list(
            "pk", "max_qty_per_order"
        )
    )  # read after the line locks (A12): an edit of the max also moved every line stamp
    for line_id, qty in per_line.items():
        line = locked.get(line_id)
        if line is None:  # deleted while the shopper was deciding (A19)
            raise _changed("ended")
        if not line.starts_at <= now < line.ends_at:
            raise _changed("ended")
        maximum = maxima.get(line.offer_id)
        if (
            line.updated_at.isoformat() != stamps.get(line_id)
            or qty > line.left
            or (maximum is not None and qty > maximum)
        ):
            raise _changed("changed")
    for line_id, qty in per_line.items():
        line = locked[line_id]
        line.reserved_qty += qty
        line.save(update_fields=["reserved_qty"])
    OfferUse.objects.bulk_create(
        OfferUse(
            offer_line_id=ql.offer_line_id,
            order_line_id=row.pk,
            qty=ql.qty,
            state=OfferUseState.RESERVED,
            reserved_at=now,
        )
        for row, ql in parts
    )


def _uses_of(order: Any) -> list[tuple[int, int, int, str]]:
    """(use id, offer line id, qty, state) of the order's uses: the one SELECT of release /
    consume (no offer flag on the order, A20)."""
    return list(
        OfferUse.objects.filter(order_line__order_id=order.pk)
        .order_by("pk")
        .values_list("pk", "offer_line_id", "qty", "state")
    )


def release(order: Any) -> int:
    """OF17: reserved -> released and `reserved_qty` back, idempotent. Returns the rows changed."""
    reserved = [u for u in _uses_of(order) if u[3] == OfferUseState.RESERVED]
    if not reserved:
        return 0
    locked = _lock_lines({line_id for _pk, line_id, _q, _s in reserved})
    now = timezone.now()
    changed = 0
    for use_id, line_id, qty, _state in reserved:
        flipped = OfferUse.objects.filter(pk=use_id, state=OfferUseState.RESERVED).update(
            state=OfferUseState.RELEASED, released_at=now
        )
        if flipped:
            changed += 1
            line = locked[line_id]
            line.reserved_qty -= qty
            line.save(update_fields=["reserved_qty"])
    return changed


def consume(order: Any) -> int:
    """OF18: reserved -> consumed, `reserved_qty -> sold_qty`, idempotent, even when the offer
    ended or was edited since. When the order has offer rows but none is reserved or consumed
    (all were released) it logs `marketing.offer_use_missing` and never blocks the delivery."""
    uses = _uses_of(order)
    reserved = [u for u in uses if u[3] == OfferUseState.RESERVED]
    if not reserved:
        if uses and not any(u[3] == OfferUseState.CONSUMED for u in uses):
            logger.warning("marketing.offer_use_missing order=%s", order.pk)
        return 0
    locked = _lock_lines({line_id for _pk, line_id, _q, _s in reserved})
    now = timezone.now()
    changed = 0
    for use_id, line_id, qty, _state in reserved:
        flipped = OfferUse.objects.filter(pk=use_id, state=OfferUseState.RESERVED).update(
            state=OfferUseState.CONSUMED, consumed_at=now
        )
        if flipped:
            changed += 1
            line = locked[line_id]
            line.reserved_qty -= qty
            line.sold_qty += qty
            line.save(update_fields=["reserved_qty", "sold_qty"])
    return changed
