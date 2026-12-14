"""Owner-only reads: cost and profit (V24). Staff code never imports this module."""

from decimal import Decimal
from typing import Any

from .models import OrderCost, OrderLineCost
from .selectors import OrderView, staff_order_view


def owner_order_view(order_id: int) -> tuple[OrderView, dict[str, Any]] | None:
    """The staff view plus the owner-only cost rows."""
    view = staff_order_view(order_id)
    if view is None:
        return None
    line_costs = list(
        OrderLineCost.objects.filter(order_line__order_id=order_id).values(
            "order_line_id", "cost_total", "profit", "cost_mixed_vat", "computed_at"
        )
    )
    shipping = (
        OrderCost.objects.filter(order_id=order_id).values_list("shipping_cost_to_shop", flat=True)
    ).first()
    costs = {
        "lines": line_costs,
        "shipping_cost_to_shop": shipping,
        "profit_total": sum((r["profit"] for r in line_costs), Decimal("0.00")),
    }
    return view, costs
