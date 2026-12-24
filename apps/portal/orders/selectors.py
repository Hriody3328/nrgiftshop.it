"""Reads of the orders list page that the orders app's selectors do not have.

`list_summary` gives the cards at the top of the list their numbers, in one query over the listed
orders (same search and filters):
- one status card per tab (All / New / Confirmed / Shipped): how many orders it holds and their
  value (Σ `total`). The All card's value leaves out the orders that are no sale (rejected,
  expired, cancelling, cancelled, delivery refused, returned), so it is not inflated by them;
- the "To collect" card: the orders that still owe money and how much (Σ `balance_due` > 0 over
  Confirmed / Shipped / Ready for pickup), the same set as the list's "Payment due" filter.

The status sets mirror `apps.orders.portal_selectors` (the `tab` branch of `order_list`, `_due_q`);
`apps/portal/tests/test_orders_list.py` (`test_tab_counts_match_the_tabs`,
`test_to_collect_matches_the_due_filter`) keeps them equal. No cost or profit here: every portal
user sees these amounts, as on Home."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db.models import Count, Q, QuerySet, Sum

from apps.orders.models import OrderStatus as S

ZERO = Decimal("0.00")
TAB_STATUSES: dict[str, tuple[str, ...]] = {
    "new": (S.NEW,),
    "confirmed": (S.CONFIRMED,),
    "shipped": (S.SHIPPED, S.READY_FOR_PICKUP),
}
NO_SALE: tuple[str, ...] = (
    S.REJECTED,
    S.EXPIRED,
    S.CANCELLING,
    S.CANCELLED,
    S.DELIVERY_REFUSED,
    S.RETURNED,
)
COLLECTABLE: tuple[str, ...] = (S.CONFIRMED, S.SHIPPED, S.READY_FOR_PICKUP)
TAB_KEYS = ("all", *TAB_STATUSES)


@dataclass(frozen=True)
class ListSummary:
    counts: dict[str, int]  # tab key -> orders
    amounts: dict[str, Decimal]  # tab key -> Σ total (All: without NO_SALE)
    collect_count: int
    collect_amount: Decimal


def list_summary(orders: "QuerySet[Any]") -> ListSummary:
    """The cards' numbers over `orders`: the list's queryset for the "all" tab with the search and
    filters applied, with `balance_due` annotated (`order_list` does). One query."""
    status_of: dict[str, Q | None] = {
        "all": None,
        **{k: Q(status__in=v) for k, v in TAB_STATUSES.items()},
    }
    value_of = {"all": ~Q(status__in=NO_SALE), **{k: status_of[k] for k in TAB_STATUSES}}
    due = Q(status__in=COLLECTABLE, balance_due__gt=0)
    found = orders.order_by().aggregate(
        **{f"n_{k}": Count("pk", filter=status_of[k]) for k in TAB_KEYS},
        **{f"v_{k}": Sum("total", filter=value_of[k]) for k in TAB_KEYS},
        collect_n=Count("pk", filter=due),
        collect_v=Sum("balance_due", filter=due),
    )
    return ListSummary(
        counts={k: int(found[f"n_{k}"] or 0) for k in TAB_KEYS},
        amounts={k: found[f"v_{k}"] or ZERO for k in TAB_KEYS},
        collect_count=int(found["collect_n"] or 0),
        collect_amount=found["collect_v"] or ZERO,
    )
