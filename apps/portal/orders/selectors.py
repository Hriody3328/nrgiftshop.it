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
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import Count, Q, QuerySet, Sum
from django.utils import timezone

from apps.orders.models import Order, Payment
from apps.orders.models import OrderStatus as S
from apps.orders.selectors import SIGNED_AMOUNT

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


@dataclass(frozen=True)
class CounterSummary:
    today_count: int
    today_amount: Decimal
    month_count: int
    month_amount: Decimal
    cash_amount: Decimal
    card_amount: Decimal


def _local_start(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min), timezone.get_current_timezone())


def counter_summary(orders: "QuerySet[Any]", *, today: date) -> CounterSummary:
    """The Counter tab's cards over `orders` (store orders with the search, never the `pm`
    filter, so a card does not read 0 while the other one is selected). Two queries.

    - counts: sales created in the window, cancelled / returned ones left out (`NO_SALE`), and
      PayPal sales still waiting (New, plan-024): they are not sales yet;
    - money: net takings, Σ `SIGNED_AMOUNT` of the payment rows dated in the window (a refund,
      reversal or reinstatement counts when it is booked), so the cards match the ledger. Cash and
      Card are the month's net by method (`cash` / `card_terminal`)."""
    day_start = _local_start(today)
    next_day = _local_start(today + timedelta(days=1))
    month_start = _local_start(today.replace(day=1))
    ids = orders.order_by().values("pk")
    sold = Order.objects.filter(pk__in=ids).exclude(status__in=(*NO_SALE, S.NEW))
    counts = sold.aggregate(
        today=Count("pk", filter=Q(created_at__gte=day_start, created_at__lt=next_day)),
        month=Count("pk", filter=Q(created_at__gte=month_start, created_at__lt=next_day)),
    )
    in_today = Q(created_at__gte=day_start, created_at__lt=next_day)
    in_month = Q(created_at__gte=month_start, created_at__lt=next_day)
    money = Payment.objects.filter(order_id__in=ids).aggregate(
        today=Sum(SIGNED_AMOUNT, filter=in_today),
        month=Sum(SIGNED_AMOUNT, filter=in_month),
        cash=Sum(SIGNED_AMOUNT, filter=in_month & Q(method="cash")),
        card=Sum(SIGNED_AMOUNT, filter=in_month & Q(method="card_terminal")),
    )
    return CounterSummary(
        today_count=int(counts["today"] or 0),
        today_amount=money["today"] or ZERO,
        month_count=int(counts["month"] or 0),
        month_amount=money["month"] or ZERO,
        cash_amount=money["cash"] or ZERO,
        card_amount=money["card"] or ZERO,
    )
