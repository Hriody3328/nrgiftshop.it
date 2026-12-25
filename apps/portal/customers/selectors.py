"""Reads of the portal Customers list that the shared customer selectors do not give.

The cards above the list (owner 2026-12-25: the customers list in the same pattern as the stock /
purchases / orders / suppliers lists): `card_counts` says how many customers each card holds for
the current search, in one query, splitting the rows of `customer_rows(q)` exactly as
`customer_rows(q, level)` and `with_show` filter them (`apps/portal/tests/test_customers_pages.py
::test_card_counts_match_the_lists` keeps them equal). `owed` is the money on the cards: the view
asks for it for the owner only.

"Due" is the rows' "Open" rule (`with_money`): an order that is not done with something left to
pay. `DONE_STATUSES` holds every status `with_money` leaves out, so one exclude says the same."""

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from django.db.models import Count, Exists, OuterRef, Q, QuerySet, Sum
from django.utils import timezone

from apps.orders import customer_list_selectors as sel
from apps.orders.models import Order
from apps.orders.selectors import annotate_balance
from apps.orders.tokens import DONE_STATUSES

ZERO = Decimal("0.00")
CARD_KEYS = ("all", "guest", "registered", "verified", "due", "month", "inactive")
# a customer row's profile is complete: a name, a phone and an address (see `customer_rows`)
_COMPLETE = Q(has_address=True, profile_phone__gt="") & ~Q(full_name="")


def month_start(today: date) -> datetime:
    """Midnight of the first day of `today`'s month, shop time."""
    first = datetime.combine(today.replace(day=1), time.min)
    return timezone.make_aware(first, timezone.get_current_timezone())


def open_orders() -> QuerySet[Any]:
    """Orders with something left to pay that are not done (a row's "Open" amount)."""
    orders: QuerySet[Any] = annotate_balance(Order.objects.exclude(status__in=DONE_STATUSES))
    return orders.filter(balance_due__gt=0)


def _has_due() -> Exists:
    return Exists(open_orders().filter(user_id=OuterRef("pk")))


def with_show(qs: QuerySet[Any], show: str, *, today: date) -> QuerySet[Any]:
    """`customer_rows` narrowed to one filter card: due / month / inactive (else unchanged)."""
    if show == "due":
        return qs.filter(_has_due())
    if show == "month":
        return qs.filter(date_joined__gte=month_start(today))
    if show == "inactive":
        return qs.filter(is_active=False)
    return qs


def card_counts(q: str, *, today: date) -> dict[str, int]:
    """`CARD_KEYS` -> how many customers match the search `q` and the card."""
    found = (
        sel.customer_rows(q)
        .order_by()
        .annotate(has_due=_has_due())
        .aggregate(
            all=Count("pk"),
            verified=Count("pk", filter=Q(is_verified=True)),
            registered=Count("pk", filter=Q(is_verified=False) & _COMPLETE),
            guest=Count("pk", filter=Q(is_verified=False) & ~_COMPLETE),
            due=Count("pk", filter=Q(has_due=True)),
            month=Count("pk", filter=Q(date_joined__gte=month_start(today))),
            inactive=Count("pk", filter=Q(is_active=False)),
        )
    )
    return {key: int(found[key] or 0) for key in CARD_KEYS}


def owed(q: str) -> tuple[Decimal, Decimal]:
    """(what every customer still owes, what the customers matching `q` owe), in one query: the
    sum of the open orders' balances. The first ignores the search, as suppliers' "Owed"."""
    matched = sel.customer_rows(q).order_by().values("pk")
    found = (
        open_orders()
        .filter(user_id__in=sel.customers().values("pk"))
        .aggregate(
            total=Sum("balance_due"),
            matched=Sum("balance_due", filter=Q(user_id__in=matched)),
        )
    )
    return found["total"] or ZERO, found["matched"] or ZERO
