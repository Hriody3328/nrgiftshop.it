"""Owner-only reads: cost and profit (V24). Staff code never imports this module."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.db.models import DecimalField, Exists, F, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce, Least
from django.db.models.query import QuerySet

from apps.audit.models import ActivityLog
from apps.stock.models import OrderLineLot, StockMovement

from .insight_selectors import SOLD, Window, bucket
from .models import (
    RETURN_PAID_BACK,
    CustomerReturn,
    CustomerReturnLine,
    OrderCost,
    OrderLineCost,
    ReturnLineCost,
    ReturnPartKind,
    ReturnPartStatus,
    ReturnRefund,
    ReturnStatus,
)
from .pricing import coupon_share
from .selectors import OrderView, staff_order_view

ZERO = Decimal("0.00")
_MONEY = DecimalField(max_digits=12, decimal_places=2)
_FINISHED_RETURNS = (ReturnStatus.REFUNDED, ReturnStatus.CLOSED)


def owner_order_view(order_id: int) -> tuple[OrderView, dict[str, Any]] | None:
    """The staff view plus the owner-only cost rows."""
    view = staff_order_view(order_id)
    if view is None:
        return None
    costs = owner_costs(order_id)
    return view, costs


def owner_costs(order_id: int) -> dict[str, Any]:
    """Only the cost and profit block of one order (the detail page already holds the staff view
    from `portal_selectors.order_page`, so it must not call `owner_order_view`). Two queries,
    four when the order has a finished return."""
    line_costs = list(
        OrderLineCost.objects.filter(order_line__order_id=order_id).values(
            "order_line_id", "cost_total", "profit", "cost_mixed_vat", "computed_at"
        )
    )
    # `returned` saves a query on the usual order: a return needs a delivered order, which has
    # this row
    returned = ReturnLineCost.objects.filter(
        return_line__customer_return__order_id=OuterRef("order_id")
    )
    head = (
        OrderCost.objects.filter(order_id=order_id)
        .values("shipping_cost_to_shop", returned=Exists(returned))
        .first()
    )
    shipping = head["shipping_cost_to_shop"] if head else None
    profit = sum((r["profit"] for r in line_costs), ZERO)
    returns = (
        _finished_returns(return_line__customer_return__order_id=order_id)
        if head and head["returned"]
        else []
    )
    return {
        "lines": line_costs,
        "shipping_cost_to_shop": shipping,
        "profit_total": profit,
        "returns": returns,
        "profit_net": profit + sum((r.cost_reversed - r.revenue_reversed for r in returns), ZERO),
    }


def _with_goods_paid_back(qs: "QuerySet[CustomerReturn]") -> "QuerySet[CustomerReturn]":
    """Add `goods_back`: what a finished return paid back for the goods (the revenue given back)."""
    given = (
        ReturnRefund.objects.filter(
            customer_return_id=OuterRef("pk"), status=ReturnPartStatus.COMPLETED
        )
        .order_by()
        .values("customer_return_id")
        .annotate(s=Sum(RETURN_PAID_BACK))
        .values("s")
    )
    return qs.annotate(
        goods_back=Least(  # goods first: what PayPal paid back short comes off the delivery fee
            F("goods_value"),
            Coalesce(Subquery(given, output_field=_MONEY), Value(ZERO)),
            output_field=_MONEY,
        )
    )


def profit_between(start: datetime, end: datetime) -> Decimal:
    """Σ line profit of the orders delivered in [start, end) (aware datetimes), frozen at delivery
    (`OrderLineCost`), net of the returns finished in the same window (cost regained less revenue
    given back, the rule of `_finished_returns`). The shipping cost to the shop is not subtracted
    here. One query."""
    lines = OrderLineCost.objects.filter(
        order_line__order__delivered_at__gte=start, order_line__order__delivered_at__lt=end
    ).values_list("profit", flat=True)
    regained = ReturnLineCost.objects.filter(
        return_line__customer_return__status__in=_FINISHED_RETURNS,
        return_line__customer_return__finished_at__gte=start,
        return_line__customer_return__finished_at__lt=end,
    ).values_list("cost_reversed", flat=True)
    lost = (
        _with_goods_paid_back(
            CustomerReturn.objects.filter(
                status__in=_FINISHED_RETURNS, finished_at__gte=start, finished_at__lt=end
            )
        )
        .annotate(amount=Value(ZERO, output_field=_MONEY) - F("goods_back"))
        .values_list("amount", flat=True)
    )
    rows = lines.order_by().union(regained.order_by(), lost.order_by(), all=True)
    return sum((r for r in rows if r is not None), ZERO)


# --- the charts of the portal Home (BRD 05 R1, R5) ------------------------------------------------
@dataclass
class ProfitPoint:
    """Goods sold in one day or month, net of the returns finished in it."""

    profit: Decimal = ZERO
    revenue: Decimal = ZERO  # goods only, after coupons: what the margin is taken on


def profit_by_bucket(window: Window, unit: str) -> dict[date, ProfitPoint]:
    """`profit_between`, per day or month and with the channel filter (without one the points add
    up to it). Three queries."""
    out: dict[date, ProfitPoint] = {}
    sold = (
        OrderLineCost.objects.filter(
            window.on("order_line__order__delivered_at", "order_line__order__channel")
        )
        .order_by()
        .values(b=bucket("order_line__order__delivered_at", unit))
        .annotate(p=Sum("profit"), c=Sum("cost_total"))
    )
    for r in sold:
        out[r["b"]] = ProfitPoint(r["p"], r["p"] + r["c"])
    regained = (
        ReturnLineCost.objects.filter(
            window.on(
                "return_line__customer_return__finished_at",
                "return_line__customer_return__order__channel",
            ),
            return_line__customer_return__status__in=_FINISHED_RETURNS,
        )
        .order_by()
        .values(b=bucket("return_line__customer_return__finished_at", unit))
        .annotate(c=Sum("cost_reversed"))
    )
    for back in regained:
        out.setdefault(back["b"], ProfitPoint()).profit += back["c"]
    for day, amount in (
        _with_goods_paid_back(
            CustomerReturn.objects.filter(
                window.on("finished_at", "order__channel"), status__in=_FINISHED_RETURNS
            )
        )
        .annotate(b=bucket("finished_at", unit))
        .values_list("b", "goods_back")
    ):
        if amount is not None:
            point = out.setdefault(day, ProfitPoint())
            point.profit -= amount
            point.revenue -= amount
    return out


def profit_by_product(window: Window) -> dict[int, Decimal]:
    """{product id: profit} of the orders in `insight_selectors.products_sold`."""
    rows = (
        OrderLineCost.objects.filter(
            window.on("order_line__order__delivered_at", "order_line__order__channel"),
            order_line__order__status__in=SOLD,
        )
        .order_by()
        .values(product_id=F("order_line__variant__product_id"))
        .annotate(p=Sum("profit"))
    )
    return {r["product_id"]: r["p"] for r in rows}


def refunded_for_returns(window: Window) -> Decimal:
    """The money customers got back for returns in the window (delivery fee included). A part that
    only wrote off an unpaid balance moved no money."""
    return (
        ReturnRefund.objects.filter(
            window.on("finished_at", "customer_return__order__channel"),
            status=ReturnPartStatus.COMPLETED,
        )
        .exclude(kind=ReturnPartKind.CREDIT)
        .aggregate(s=Sum(RETURN_PAID_BACK))["s"]
        or ZERO
    )


# --- returns (plan-012) --------------------------------------------------------------------------
@dataclass(frozen=True)
class MovementCost:
    """The cost of what one return line brought back, at the cost the sale took."""

    back_to_stock: Decimal
    at_risk: Decimal  # went to the damaged list
    mixed_vat: bool


def return_movement_costs(return_id: int) -> dict[int, MovementCost]:
    """{return line id: cost} from the return's stock movements. Two queries; a line that brought
    nothing back is absent."""
    rows = list(
        StockMovement.objects.filter(
            customer_return_line_id__in=CustomerReturnLine.objects.filter(
                customer_return_id=return_id
            ).values("pk")
        ).values(
            "customer_return_line_id",
            "order_line_id",
            "lot_id",
            "on_hand_delta",
            "damaged_delta",
            "lot__cost_includes_vat",
        )
    )
    unit = {
        (r["order_line_id"], r["lot_id"]): r["unit_cost"]
        for r in OrderLineLot.objects.filter(
            order_line_id__in={r["order_line_id"] for r in rows}
        ).values("order_line_id", "lot_id", "unit_cost")
    }
    sums: dict[int, list[Decimal]] = {}
    vat: dict[int, set[bool]] = {}
    for r in rows:
        cost = unit[(r["order_line_id"], r["lot_id"])]
        line = sums.setdefault(r["customer_return_line_id"], [ZERO, ZERO])
        line[0] += cost * r["on_hand_delta"]
        line[1] += cost * r["damaged_delta"]
        vat.setdefault(r["customer_return_line_id"], set()).add(r["lot__cost_includes_vat"])
    return {pk: MovementCost(a, b, len(vat[pk]) > 1) for pk, (a, b) in sums.items()}


@dataclass(frozen=True)
class ReturnLineProfit:
    return_line_id: int
    cost_reversed: Decimal
    revenue_reversed: Decimal
    cost_mixed_vat: bool


@dataclass(frozen=True)
class ReturnProfit:
    """What one finished return took off the profit: the revenue given back, the cost regained."""

    return_id: int
    number: str
    cost_reversed: Decimal
    revenue_reversed: Decimal
    lines: list[ReturnLineProfit]


def _finished_returns(**filters: Any) -> list[ReturnProfit]:
    """The finished returns matching `filters` (on `ReturnLineCost`). The revenue is worked out
    now, never stored: what the completed parts paid back, never more than the value of the goods
    (goods first, the delivery fee is what is above it), split over the lines by their value. So a
    PayPal refund that completes late is counted. At most two queries."""
    rows = list(
        ReturnLineCost.objects.filter(
            return_line__customer_return__status__in=_FINISHED_RETURNS, **filters
        )
        .order_by("return_line__customer_return_id", "return_line__position", "return_line_id")
        .values(
            "return_line_id",
            "return_line__customer_return_id",
            "return_line__customer_return__number",
            "return_line__customer_return__goods_value",
            "cost_reversed",
            "value_weight",
            "cost_mixed_vat",
        )
    )
    if not rows:
        return []
    grouped: dict[int, list[Any]] = {}
    for r in rows:
        grouped.setdefault(r["return_line__customer_return_id"], []).append(r)
    given = dict(
        ReturnRefund.objects.filter(
            customer_return_id__in=grouped, status=ReturnPartStatus.COMPLETED
        )
        .order_by()
        .values("customer_return_id")
        .annotate(s=Sum(RETURN_PAID_BACK))
        .values_list("customer_return_id", "s")
    )
    out: list[ReturnProfit] = []
    for return_id, lines in grouped.items():
        head = lines[0]
        weights = [r["value_weight"] for r in lines]
        revenue = min(head["return_line__customer_return__goods_value"], given.get(return_id, ZERO))
        # revenue <= goods_value = the sum of the weights, so all-zero weights mean zero revenue
        shares = coupon_share(revenue, weights)
        out.append(
            ReturnProfit(
                return_id=return_id,
                number=head["return_line__customer_return__number"],
                cost_reversed=sum((r["cost_reversed"] for r in lines), ZERO),
                revenue_reversed=revenue,
                lines=[
                    ReturnLineProfit(
                        r["return_line_id"], r["cost_reversed"], share, r["cost_mixed_vat"]
                    )
                    for r, share in zip(lines, shares, strict=True)
                ],
            )
        )
    return out


def return_costs_with_cost(return_id: int) -> dict[str, Any]:
    """The owner's cost block of one return: what went back to stock and what is at risk in the
    damaged list (from the receive on), and, once finished, the profit reversal (`profit`, else
    None). At most four queries. The reversal regains the back-to-stock cost
    only: damaged units stay a loss in the profit."""
    costs = return_movement_costs(return_id)
    done = _finished_returns(return_line__customer_return_id=return_id)
    return {
        "back_to_stock": sum((c.back_to_stock for c in costs.values()), ZERO),
        "at_risk": sum((c.at_risk for c in costs.values()), ZERO),
        "lines": costs,
        "profit": done[0] if done else None,
    }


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
