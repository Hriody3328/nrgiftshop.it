"""Supplier list and detail (F2). Money appears only for purchases the viewer may see (D3)."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from .. import rules
from ..models import Purchase, Supplier
from . import Rows
from .purchases import LIVE_LINES, totals_with_cost

_ALIVE = Q(purchases__voided_at__isnull=True)
_RECENT = 5


def supplier_list(*, q: str = "", include_inactive: bool = False) -> Rows:
    """Rows (dicts): name, phone, active, purchase count and last purchase date (voided ones
    are not counted). Inactive suppliers only when asked (owner)."""
    qs = Supplier.objects.all()
    if not include_inactive:
        qs = qs.filter(active=True)
    term = q.strip()
    if term:
        qs = qs.filter(Q(name__icontains=term) | Q(phone__icontains=term))
    return (
        qs.values("id", "name", "phone", "active")
        .annotate(
            purchase_count=Count("purchases", filter=_ALIVE),
            last_purchase=Max("purchases__date", filter=_ALIVE),
        )
        .order_by("name", "id")
    )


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
        .values("id", "date", "created_by_id", "created_at", "voided_at")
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
    recent = tuple({**p, "total": totals.get(p["id"])} for p in purchases)
    return SupplierDetail(recent=recent, **row)
