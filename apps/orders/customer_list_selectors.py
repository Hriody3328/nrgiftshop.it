"""Read models of the portal Customers pages (plan-008 F19). No writes, no PayPal ids.

`customer_rows` is one query for the page of customers (order count and the flags as subqueries)
plus one for their money; the numbers are summed in Python from the page's own orders, so the cost
does not grow with the page. `customer_card` is the detail page's data (the history reasons are
the owner's: the caller passes `with_reasons`)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db.models import Count, Exists, OuterRef, Q, QuerySet, Subquery, Value
from django.db.models.functions import Coalesce

from apps.accounts.models import Address, CustomerProfile, Role, User
from apps.accounts.selectors import CustomerLevel, level_of
from apps.audit.models import ActivityLog

from .models import Channel, Order, OrderStatus
from .portal_selectors import annotate_list_extras
from .selectors import annotate_balance
from .tokens import DONE_STATUSES

ZERO = Decimal("0.00")
LEVELS = (CustomerLevel.GUEST, CustomerLevel.REGISTERED, CustomerLevel.VERIFIED)
# A cancelled / expired / rejected / refused / returned order has nothing paid or open to show.
_NOT_COUNTED = ("cancelled", "expired", "rejected", "delivery_refused", "returned")
HISTORY_ACTIONS = ("customer.verified_granted", "customer.verified_revoked")
HISTORY_LIMIT = 20


@dataclass(frozen=True)
class CustomerRow:
    user_id: int
    name: str
    email: str
    phone: str
    level: str
    verified: bool
    complete: bool  # name, phone and an address are all set
    orders: int
    paid: Decimal
    open_balance: Decimal
    active: bool


def customers() -> QuerySet[User]:
    """Customer accounts that are not erased (erased ones are hidden everywhere)."""
    return User.objects.filter(role=Role.CUSTOMER, erased_at__isnull=True)


def _annotated(qs: QuerySet[User]) -> QuerySet[Any]:
    profile = CustomerProfile.objects.filter(user_id=OuterRef("pk"))
    return qs.annotate(
        profile_phone=Coalesce(Subquery(profile.values("phone")[:1]), Value("")),
        is_verified=Coalesce(Subquery(profile.values("verified")[:1]), Value(False)),
        verified_at=Subquery(profile.values("verified_at")[:1]),
        has_address=Exists(Address.objects.filter(user_id=OuterRef("pk"))),
    )


def _complete(u: Any) -> bool:
    return bool(u.full_name.strip() and u.profile_phone.strip() and u.has_address)


def _level(u: Any) -> str:
    complete = _complete(u)
    # the owner tools show the flag itself: a flagged customer is "Verified" even when the profile
    # is incomplete, so the badge can be found and removed (the customer-facing level stays Guest;
    # the pages add "profile incomplete" from `CustomerRow.complete`)
    if u.is_verified:
        return str(CustomerLevel.VERIFIED)
    return level_of(complete=complete, verified=False)


def _with_order_count(qs: QuerySet[Any]) -> QuerySet[Any]:
    return qs.annotate(
        order_count=Coalesce(
            Subquery(
                Order.objects.filter(user_id=OuterRef("pk"))
                .order_by()
                .values("user_id")
                .annotate(n=Count("pk"))
                .values("n")
            ),
            Value(0),
        )
    )


def customer_rows(q: str = "", level: str = "") -> QuerySet[Any]:
    """The customers list as a queryset (paginate it, then call `with_money`). Search: name,
    email or phone. `level`: guest / registered / verified (anything else = all)."""
    qs: QuerySet[Any] = _annotated(customers())
    q = (q or "").strip()
    if q:
        qs = qs.filter(
            Q(full_name__icontains=q) | Q(email__icontains=q) | Q(profile_phone__icontains=q)
        )
    if level in LEVELS:
        complete = Q(has_address=True, profile_phone__gt="") & ~Q(full_name="")
        if level == CustomerLevel.VERIFIED:
            qs = qs.filter(is_verified=True)
        elif level == CustomerLevel.REGISTERED:
            qs = qs.filter(is_verified=False).filter(complete)
        else:
            qs = qs.filter(is_verified=False).exclude(complete)
    return _with_order_count(qs).order_by("-date_joined", "-pk")


def with_money(users: list[Any]) -> list[CustomerRow]:
    """Rows for one page of `customer_rows`: one more query for the paid total (Delivered /
    Partially returned) and the open balance (non-final orders with something left to pay)."""
    paid: dict[int, Decimal] = {}
    open_: dict[int, Decimal] = {}
    ids = [u.pk for u in users]
    if ids:
        base: QuerySet[Any] = annotate_balance(Order.objects.filter(user_id__in=ids))
        orders = base.exclude(status__in=_NOT_COUNTED).values_list(
            "user_id", "status", "channel", "paid_sum", "balance_due"
        )
        for user_id, status, channel, paid_sum, due in orders:
            if status in ("delivered", "partially_returned"):
                paid[user_id] = paid.get(user_id, ZERO) + paid_sum
            # plan-024: an unfinished counter sale is not money the customer owes
            held = channel == Channel.STORE and status in (
                OrderStatus.NEW,
                OrderStatus.CANCELLING,
            )
            if status not in DONE_STATUSES and due > 0 and not held:
                open_[user_id] = open_.get(user_id, ZERO) + due
    return [
        CustomerRow(
            user_id=u.pk,
            name=u.full_name,
            email=u.email,
            phone=getattr(u, "profile_phone", ""),
            level=_level(u),
            verified=bool(u.is_verified),
            complete=_complete(u),
            orders=int(getattr(u, "order_count", 0)),
            paid=paid.get(u.pk, ZERO),
            open_balance=open_.get(u.pk, ZERO),
            active=u.is_active,
        )
        for u in users
    ]


@dataclass(frozen=True)
class HistoryRow:
    at: datetime
    granted: bool
    source: str  # delivery / owner / "" for a removal
    actor: str  # who (name or email); "" = the system
    reason: str  # "" unless the caller may see reasons


@dataclass(frozen=True)
class CustomerCard:
    row: CustomerRow
    verified_at: datetime | None
    joined: datetime
    history: list[HistoryRow]


def customer_card(user_id: int, *, with_reasons: bool = False) -> CustomerCard | None:
    """The detail page's data, or None for a non-customer, an unknown id or an erased account
    (the view answers 404). Three queries (user, history, money)."""
    found = list(_with_order_count(_annotated(customers().filter(pk=user_id))))
    if not found:
        return None
    user = found[0]
    logs = (
        ActivityLog.objects.filter(
            action__in=HISTORY_ACTIONS, object_type="accounts.user", object_id=str(user.pk)
        )
        .order_by("-at", "-pk")
        .values("at", "action", "data", "actor__full_name", "actor__email")[:HISTORY_LIMIT]
    )
    history = [
        HistoryRow(
            at=r["at"],
            granted=r["action"] == "customer.verified_granted",
            source=str((r["data"] or {}).get("source", "")),
            actor=r["actor__full_name"] or r["actor__email"] or "",
            reason=str((r["data"] or {}).get("reason", "")) if with_reasons else "",
        )
        for r in logs
    ]
    row = with_money([user])[0]
    return CustomerCard(
        row=row, verified_at=user.verified_at, joined=user.date_joined, history=history
    )


def customer_orders(user_id: int) -> QuerySet[Any]:
    """The customer's orders, newest first, with `paid_sum` / `balance_due` (paginate it)."""
    return annotate_list_extras(annotate_balance(Order.objects.filter(user_id=user_id))).order_by(
        "-created_at", "-pk"
    )
