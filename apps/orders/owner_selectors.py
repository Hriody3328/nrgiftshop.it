"""Owner-only reads: cost and profit (V24). Staff code never imports this module."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db.models import Sum

from apps.audit.models import ActivityLog

from .models import OrderCost, OrderLineCost
from .selectors import OrderView, staff_order_view


def owner_order_view(order_id: int) -> tuple[OrderView, dict[str, Any]] | None:
    """The staff view plus the owner-only cost rows."""
    view = staff_order_view(order_id)
    if view is None:
        return None
    costs = owner_costs(order_id)
    return view, costs


def owner_costs(order_id: int) -> dict[str, Any]:
    """Only the cost and profit block of one order (the detail page already holds the staff view
    from `portal_selectors.order_page`, so it must not call `owner_order_view`). Two queries."""
    line_costs = list(
        OrderLineCost.objects.filter(order_line__order_id=order_id).values(
            "order_line_id", "cost_total", "profit", "cost_mixed_vat", "computed_at"
        )
    )
    shipping = (
        OrderCost.objects.filter(order_id=order_id).values_list("shipping_cost_to_shop", flat=True)
    ).first()
    return {
        "lines": line_costs,
        "shipping_cost_to_shop": shipping,
        "profit_total": sum((r["profit"] for r in line_costs), Decimal("0.00")),
    }


def profit_between(start: datetime, end: datetime) -> Decimal:
    """Σ line profit of the orders delivered in [start, end) (aware datetimes). Frozen at delivery
    (`OrderLineCost`); the shipping cost to the shop is not subtracted here."""
    total = OrderLineCost.objects.filter(
        order_line__order__delivered_at__gte=start, order_line__order__delivered_at__lt=end
    ).aggregate(s=Sum("profit"))["s"]
    return total or Decimal("0.00")


@dataclass(frozen=True)
class ActivityRow:
    """One ActivityLog entry of an order. `actor_name` is "" for the system; `note` is the staff
    note of an approved cancel (never the customer's text)."""

    actor_name: str
    action: str
    at: datetime
    note: str


def order_activity(order_id: int, limit: int = 20) -> list[ActivityRow]:
    """The newest `limit` ActivityLog rows of one order, newest first. One query."""
    rows = (
        ActivityLog.objects.filter(object_type="orders.order", object_id=str(order_id))
        .select_related("actor")
        .order_by("-at", "-id")[:limit]
    )
    out: list[ActivityRow] = []
    for r in rows:
        note = r.data.get("note") if isinstance(r.data, dict) else ""
        name = ""
        if r.actor is not None:
            name = r.actor.full_name or r.actor.username or r.actor.email or ""
        out.append(
            ActivityRow(
                actor_name=name,
                action=r.action,
                at=r.at,
                note=note if isinstance(note, str) else "",
            )
        )
    return out
