"""Supplier list and detail (F2). Money appears only for purchases the viewer may see (D3)."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.db.models import BooleanField, Count, Exists, ExpressionWrapper, Max, OuterRef, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from .. import rules
from ..models import DUE_STATES, Purchase, Supplier
from . import Rows
from .purchases import LIVE_LINES, month_bounds, totals_with_cost

_ALIVE = Q(purchases__voided_at__isnull=True)
_RECENT = 5


def _search(term: str) -> Q:
    return (
        Q(name__icontains=term)
        | Q(phone__icontains=term)
        | Q(email__icontains=term)
        | Q(vat_no__icontains=term)
    )


def supplier_list(
    *,
    q: str = "",
    include_inactive: bool = False,
    inactive_only: bool = False,
    ids: Collection[int] | None = None,
    today: date | None = None,
) -> Rows:
    """Rows (dicts): name, phone, email, vat_no, active, purchase count, last purchase date and
    this month's purchase count (voided ones are not counted). Active suppliers only, unless
    `include_inactive` (both) or `inactive_only` (owner). `ids` narrows to those suppliers."""
    qs = Supplier.objects.all()
    if inactive_only:
        qs = qs.filter(active=False)
    elif not include_inactive:
        qs = qs.filter(active=True)
    term = q.strip()
    if term:
        qs = qs.filter(_search(term))
    if ids is not None:
        qs = qs.filter(pk__in=ids)
    first, following = month_bounds(today or timezone.localdate())
    return (
        qs.values("id", "name", "phone", "email", "vat_no", "active")
        .annotate(
            purchase_count=Count("purchases", filter=_ALIVE),
            last_purchase=Max("purchases__date", filter=_ALIVE),
            month_count=Count(
                "purchases",
                filter=_ALIVE & Q(purchases__date__gte=first, purchases__date__lt=following),
            ),
        )
        .order_by("name", "id")
    )


@dataclass(frozen=True)
class SupplierFlag:
    """One supplier for the filter cards: `match` = it fits the search, `month` = a live purchase
    dated this month."""

    id: int
    active: bool
    match: bool
    month: bool


def supplier_flags(*, q: str = "", today: date | None = None) -> list[SupplierFlag]:
    """Every supplier with its search / month flags, in one query (the number of suppliers is
    small). The view counts the cards from this, with the balances for the owner. No money."""
    first, following = month_bounds(today or timezone.localdate())
    this_month = Purchase.objects.filter(
        supplier_id=OuterRef("pk"),
        voided_at__isnull=True,
        date__gte=first,
        date__lt=following,
    )
    term = q.strip()
    match = ExpressionWrapper(_search(term) if term else Q(pk__isnull=False), BooleanField())
    rows = Supplier.objects.annotate(_match=match, _month=Exists(this_month)).values_list(
        "pk", "active", "_match", "_month"
    )
    return [SupplierFlag(pk, active, bool(m), bool(mo)) for pk, active, m, mo in rows]


@dataclass(frozen=True)
class SupplierDetail:
    id: int
    name: str
    phone: str
    email: str
    vat_no: str
    notes: str
    active: bool
    updated_at: datetime  # the form's `loaded_at`
    recent: tuple[dict[str, Any], ...]  # last 5 purchases; `total` is None unless allowed


def supplier_detail(
    supplier_id: int, *, viewer: object, now: datetime | None = None
) -> SupplierDetail | None:
    """The supplier and its last 5 purchases. `total` is filled only for purchases the viewer
    may see (owner, or the author inside the window), so staff get no other money."""
    row = (
        Supplier.objects.filter(pk=supplier_id)
        .values("id", "name", "phone", "email", "vat_no", "notes", "active", "updated_at")
        .first()
    )
    if row is None:
        return None
    clock = now or timezone.now()
    purchases = list(
        Purchase.objects.filter(supplier_id=supplier_id)
        .values("id", "number", "date", "pay_state", "created_by_id", "created_at", "voided_at")
        .annotate(
            line_count=Count("lines", filter=LIVE_LINES),
            units=Coalesce(Sum("lines__qty", filter=LIVE_LINES), 0),
        )
        .order_by("-date", "-id")[:_RECENT]
    )
    visible = [
        p["id"]
        for p in purchases
        if rules.can_see_purchase_costs(p["created_by_id"], p["created_at"], viewer, clock)
    ]
    totals: dict[int, Decimal] = totals_with_cost(visible) if visible else {}
    recent = tuple(
        {
            **p,
            "total": totals.get(p["id"]),
            # the stored state only (a mark, never an amount): something is left to pay
            "due_mark": p["voided_at"] is None and p["pay_state"] in DUE_STATES,
        }
        for p in purchases
    )
    return SupplierDetail(recent=recent, **row)
