"""Rate analysis (F10, F11), OWNER ONLY: every function here returns costs. Nothing derived is
stored; it is computed on read, so a corrected typo can never leave a stale flag.

"New" = the latest non-voided purchase lot of the variant, latest = (received_on, id). "Old" =
the lot before it in the same IVA mode (adjustment lots never count). Costs of different IVA
modes are never compared (Q23): `comparable=False` says so.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.conf import settings
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.catalogue.models import Variant
from apps.catalogue.services.prices import PRICE_CHANGED

from .. import rules
from ..models import LotSource, StockLot

_ONE_DECIMAL = Decimal("0.1")


def change_pct(old_cost: Decimal, new_cost: Decimal) -> Decimal | None:
    """(new - old) / old in percent, one decimal, half up. None when old is 0 (shown as "—")."""
    if old_cost <= 0:
        return None
    return ((new_cost - old_cost) * 100 / old_cost).quantize(_ONE_DECIMAL, rounding=ROUND_HALF_UP)


def _jump_pct() -> int:
    return int(settings.STOCK_RATE_JUMP_PCT)


@dataclass(frozen=True)
class LotSide:
    """One side of the old / new table."""

    lot_id: int
    received_on: date
    unit_cost: Decimal
    cost_includes_vat: bool
    qty_left: int
    profit: Decimal | None  # price - unit cost (None without a price)
    margin: Decimal | None  # percent, one decimal


@dataclass(frozen=True)
class RateChange:
    variant_id: int
    price: Decimal | None
    new: LotSide
    old: LotSide | None  # None when no earlier lot has the same IVA mode
    comparable: bool  # False: earlier lots exist but only in the other IVA mode
    change_pct: Decimal | None  # None: not comparable, or old cost 0 ("—")
    jump: bool
    suggested_price: Decimal | None
    price_changed_on: date | None = None  # a price change after the new lot arrived (no suggestion)


def _side(lot: Mapping[str, Any], price: Decimal | None) -> LotSide:
    cost: Decimal = lot["unit_cost"]
    return LotSide(
        lot_id=lot["id"],
        received_on=lot["received_on"],
        unit_cost=cost,
        cost_includes_vat=lot["cost_includes_vat"],
        qty_left=lot["qty_left"],
        profit=None if price is None else price - cost,
        margin=rules.margin_pct(price, cost),
    )


def _price_changed_after(variant_id: int, since: datetime) -> date | None:
    """Day of the first logged price change of the variant after `since`, else None."""
    at = (
        ActivityLog.objects.filter(action=PRICE_CHANGED, data__variant_id=variant_id, at__gt=since)
        .order_by("at", "id")
        .values_list("at", flat=True)
        .first()
    )
    return None if at is None else timezone.localtime(at).date()


def rate_change(variant_id: int) -> RateChange | None:
    """Old lot vs new lot of one variant. None when the variant has fewer than two purchase lots
    (nothing to compare) or does not exist."""
    price = Variant.objects.filter(pk=variant_id).values_list("price", flat=True).first()
    lots = list(
        StockLot.objects.filter(
            variant_id=variant_id, source=LotSource.PURCHASE, voided_at__isnull=True
        )
        .order_by("-received_on", "-id")
        .values("id", "received_on", "unit_cost", "cost_includes_vat", "qty_left", "created_at")[
            :200
        ]
    )
    if len(lots) < 2:
        return None
    new = lots[0]
    old = next((x for x in lots[1:] if x["cost_includes_vat"] == new["cost_includes_vat"]), None)
    new_side = _side(new, price)
    if old is None:
        return RateChange(variant_id, price, new_side, None, False, None, False, None)
    old_side = _side(old, price)
    new_cost, old_cost = new_side.unit_cost, old_side.unit_cost
    # The suggestion scales the price that was in force when the new lot arrived. Once the price
    # has been changed after that moment (for example by "Set price"), the current price already
    # reflects it, and scaling it again would compound (10 -> 12 would suggest 14.40). So: any
    # price change after the new lot arrived means no suggestion, only a "price updated" note.
    changed_on = _price_changed_after(variant_id, new["created_at"])
    suggestion = None if changed_on else rules.suggested_price(price, old_cost, new_cost)
    return RateChange(
        variant_id=variant_id,
        price=price,
        new=new_side,
        old=old_side,
        comparable=True,
        change_pct=change_pct(old_cost, new_cost),
        jump=rules.is_rate_jump(old_cost, new_cost, _jump_pct()),
        suggested_price=suggestion,
        price_changed_on=changed_on,
    )


@dataclass(frozen=True)
class RateJump:
    variant_id: int
    lot_id: int
    purchase_id: int | None
    sku: str
    name_it: str
    name_en: str
    received_on: date
    old_cost: Decimal
    new_cost: Decimal
    cost_includes_vat: bool
    change_pct: Decimal | None  # None when the old cost was 0 ("—")


def rate_jumps(
    since: date,
    limit: int | None = None,
    *,
    purchase_id: int | None = None,
    latest_only: bool = False,
) -> list[RateJump]:
    """Purchase lots received on or after `since` whose cost is at least STOCK_RATE_JUMP_PCT %
    above the previous lot of the same variant and IVA mode. Newest first."""
    earlier = Q(received_on__lt=OuterRef("received_on")) | Q(
        received_on=OuterRef("received_on"), id__lt=OuterRef("id")
    )
    previous = (
        StockLot.objects.filter(
            earlier,
            variant_id=OuterRef("variant_id"),
            source=LotSource.PURCHASE,
            voided_at__isnull=True,
            cost_includes_vat=OuterRef("cost_includes_vat"),
        )
        .order_by("-received_on", "-id")
        .values("unit_cost")[:1]
    )
    lots = StockLot.objects.filter(
        source=LotSource.PURCHASE, voided_at__isnull=True, received_on__gte=since
    )
    if purchase_id is not None:
        lots = lots.filter(purchase_line__purchase_id=purchase_id)
    if latest_only:  # drop lots that a newer live purchase lot of the same variant replaced
        newer = StockLot.objects.filter(
            Q(received_on__gt=OuterRef("received_on"))
            | Q(received_on=OuterRef("received_on"), id__gt=OuterRef("id")),
            variant_id=OuterRef("variant_id"),
            source=LotSource.PURCHASE,
            voided_at__isnull=True,
        )
        lots = lots.exclude(Exists(newer))
    rows = (
        lots.annotate(old_cost=Subquery(previous))
        .filter(old_cost__isnull=False)
        .order_by("-received_on", "-id")
        .values(
            "id",
            "variant_id",
            "received_on",
            "unit_cost",
            "old_cost",
            "cost_includes_vat",
            sku=F("variant__sku"),
            name_it=F("variant__product__name_it"),
            name_en=F("variant__product__name_en"),
            purchase_id=F("purchase_line__purchase_id"),
        )
    )
    out: list[RateJump] = []
    for r in rows:
        if not rules.is_rate_jump(r["old_cost"], r["unit_cost"], _jump_pct()):
            continue
        out.append(
            RateJump(
                variant_id=r["variant_id"],
                lot_id=r["id"],
                purchase_id=r["purchase_id"],
                sku=r["sku"],
                name_it=r["name_it"],
                name_en=r["name_en"] or r["name_it"],
                received_on=r["received_on"],
                old_cost=r["old_cost"],
                new_cost=r["unit_cost"],
                cost_includes_vat=r["cost_includes_vat"],
                change_pct=change_pct(r["old_cost"], r["unit_cost"]),
            )
        )
        if limit is not None and len(out) >= limit:
            break
    return out
