"""Reads for the portal coupon screens (plan-011 F9, K26, R14). No writes, no business rules
beyond the derived display status."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db.models import Count, F, OuterRef, Q, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.catalogue.models import Category, Product

from .identity import mask_code
from .models import (
    LIVE_STATES,
    Coupon,
    CouponKind,
    CouponRecipient,
    CouponStatus,
    CouponTarget,
    CouponUse,
    TargetMode,
    UseState,
)

STATUSES = ("active", "scheduled", "paused", "expired", "used_up")
PICK_LIMIT = 20
LOCKED_FIELDS = ("code", "kind", "value", "max_discount")  # K26


def display_status(
    status: str,
    starts_at: datetime,
    ends_at: datetime | None,
    max_uses: int | None,
    uses: int,
    now: datetime,
) -> str:
    """Scheduled / Active / Paused / Expired / Used up (K2). Paused wins, then expired, used up."""
    if status == CouponStatus.PAUSED:
        return "paused"
    if ends_at is not None and ends_at <= now:
        return "expired"
    if max_uses is not None and uses >= max_uses:
        return "used_up"
    if starts_at > now:
        return "scheduled"
    return "active"


def coupon_list(*, q: str = "", status: str = "", now: datetime | None = None) -> QuerySet[Coupon]:
    """ONE query for the whole list (R14). Annotations: `uses_count` (reserved + consumed),
    `discount_given` (consumed), `discount_pending` (reserved), `shipping_waived_total`
    (consumed). Newest first; the caller paginates. `status` filters by the derived status."""
    now = now or timezone.now()
    live = Q(uses__state__in=LIVE_STATES)
    qs: Any = Coupon.objects.annotate(
        uses_count=Count("uses", filter=live),
        discount_given=Sum("uses__discount", filter=Q(uses__state=UseState.CONSUMED)),
        discount_pending=Sum("uses__discount", filter=Q(uses__state=UseState.RESERVED)),
        shipping_waived_total=Sum("uses__shipping_waived", filter=Q(uses__state=UseState.CONSUMED)),
    )
    term = q.strip()
    if term:
        qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term))
    if status:
        qs = _filter_status(qs, status, now)
    return qs.order_by("-created_at", "-id")


def _filter_status(qs: Any, status: str, now: datetime) -> Any:
    from django.db.models import F

    not_ended = Q(ends_at__isnull=True) | Q(ends_at__gt=now)
    not_used_up = Q(max_uses__isnull=True) | Q(uses_count__lt=F("max_uses"))
    live = Q(status=CouponStatus.ACTIVE) & not_ended & not_used_up
    if status == "paused":
        return qs.filter(status=CouponStatus.PAUSED)
    if status == "expired":
        return qs.filter(status=CouponStatus.ACTIVE, ends_at__lte=now)
    if status == "used_up":
        return (
            qs.filter(status=CouponStatus.ACTIVE)
            .filter(not_ended, max_uses__isnull=False)
            .filter(uses_count__gte=F("max_uses"))
        )
    if status == "scheduled":
        return qs.filter(live, starts_at__gt=now)
    if status == "active":
        return qs.filter(live, starts_at__lte=now)
    return qs


def coupon_status_counts(*, q: str = "", now: datetime | None = None) -> dict[str, int]:
    """How many coupons each list filter holds for this search: {"": all, "active": n, ...}.
    ONE query. The conditions mirror `_filter_status` (a test keeps the two equal)."""
    now = now or timezone.now()
    used = Coalesce(
        Subquery(
            CouponUse.objects.filter(coupon=OuterRef("pk"), state__in=LIVE_STATES)
            .order_by()
            .values("coupon")
            .annotate(n=Count("pk"))
            .values("n")[:1]
        ),
        0,
    )
    qs = Coupon.objects.annotate(used_n=used)
    term = q.strip()
    if term:
        qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term))
    not_ended = Q(ends_at__isnull=True) | Q(ends_at__gt=now)
    not_used_up = Q(max_uses__isnull=True) | Q(used_n__lt=F("max_uses"))
    live = Q(status=CouponStatus.ACTIVE) & not_ended & not_used_up
    conditions = {
        "active": live & Q(starts_at__lte=now),
        "scheduled": live & Q(starts_at__gt=now),
        "paused": Q(status=CouponStatus.PAUSED),
        "expired": Q(status=CouponStatus.ACTIVE, ends_at__lte=now),
        "used_up": Q(status=CouponStatus.ACTIVE)
        & not_ended
        & Q(max_uses__isnull=False, used_n__gte=F("max_uses")),
    }
    row = qs.aggregate(all=Count("pk"), **{k: Count("pk", filter=c) for k, c in conditions.items()})
    return {"": int(row["all"]), **{k: int(row[k]) for k in conditions}}


def discount_given_total() -> Decimal:
    """The discount every coupon has given on completed orders (consumed uses), in euro."""
    total = CouponUse.objects.filter(state=UseState.CONSUMED).aggregate(v=Sum("discount"))["v"]
    return total if total is not None else Decimal("0.00")


@dataclass(frozen=True)
class CouponDetail:
    coupon: Coupon
    include_categories: tuple[int, ...]
    include_products: tuple[int, ...]
    exclude_categories: tuple[int, ...]
    exclude_products: tuple[int, ...]
    recipients_count: int
    recipient_emails: tuple[str, ...]  # filled for the owner only (`include_emails=True`)
    uses_count: int  # reserved + consumed
    has_uses: bool  # any CouponUse row: locks code / kind / value / max_discount (K26)
    locked_fields: tuple[str, ...]
    discount_given: Decimal
    status: str  # derived display status
    loaded_at: str  # pass back as `loaded_at` (the stale guard) after `datetime.fromisoformat`


def coupon_detail(
    coupon_id: int, *, include_emails: bool = False, now: datetime | None = None
) -> CouponDetail | None:
    """Everything the form needs, incl. which fields are locked. None when the id is unknown."""
    now = now or timezone.now()
    coupon = Coupon.objects.filter(pk=coupon_id).first()
    if coupon is None:
        return None
    ids: dict[tuple[str, str], list[int]] = {}
    for mode, cat, prod in (
        CouponTarget.objects.filter(coupon_id=coupon_id)
        .values_list("mode", "category_id", "product_id")
        .order_by("id")
    ):
        if cat is not None:
            ids.setdefault((mode, "c"), []).append(cat)
        if prod is not None:
            ids.setdefault((mode, "p"), []).append(prod)
    recipients = CouponRecipient.objects.filter(coupon_id=coupon_id)
    emails = (
        tuple(recipients.exclude(email_key="").order_by("id").values_list("email_key", flat=True))
        if include_emails
        else ()
    )
    agg = CouponUse.objects.filter(coupon_id=coupon_id).aggregate(
        any=Count("pk"),
        live=Count("pk", filter=Q(state__in=LIVE_STATES)),
        given=Sum("discount", filter=Q(state=UseState.CONSUMED)),
    )
    has_uses = agg["any"] > 0
    return CouponDetail(
        coupon=coupon,
        include_categories=tuple(ids.get((TargetMode.INCLUDE, "c"), [])),
        include_products=tuple(ids.get((TargetMode.INCLUDE, "p"), [])),
        exclude_categories=tuple(ids.get((TargetMode.EXCLUDE, "c"), [])),
        exclude_products=tuple(ids.get((TargetMode.EXCLUDE, "p"), [])),
        recipients_count=recipients.count(),
        recipient_emails=emails,
        uses_count=agg["live"],
        has_uses=has_uses,
        locked_fields=LOCKED_FIELDS if has_uses else (),
        discount_given=agg["given"] or Decimal("0.00"),
        status=display_status(
            coupon.status, coupon.starts_at, coupon.ends_at, coupon.max_uses, agg["live"], now
        ),
        loaded_at=coupon.updated_at.isoformat(),
    )


@dataclass(frozen=True)
class Choice:
    id: int
    label: str


def product_choices(q: str = "", *, limit: int = PICK_LIMIT) -> list[Choice]:
    """Product search for the picker: at most `limit` (20) by Italian name or SKU-less text."""
    qs = Product.objects.order_by("name_it", "id")
    term = q.strip()
    if term:
        qs = qs.filter(Q(name_it__icontains=term) | Q(name_en__icontains=term))
    return [
        Choice(p["id"], p["name_it"]) for p in qs.values("id", "name_it")[: min(limit, PICK_LIMIT)]
    ]


def category_choices() -> list[Choice]:
    return [
        Choice(c["id"], c["name_it"])
        for c in Category.objects.order_by("name_it", "id").values("id", "name_it")
    ]


def kind_label(kind: str) -> str:
    return str(CouponKind(kind).label) if kind in CouponKind.values else kind


def code_for_viewer(code: str, *, personal: bool, owner: bool) -> str:
    """What a portal viewer may read: a personal code is masked for everyone but the owner."""
    return code if owner or not personal else mask_code(code)


def order_code_for_viewer(code: str, *, owner: bool) -> str:
    """The coupon code printed on an order: masked when it is a personal one and the viewer is
    not the owner (one query, only for a non-owner with a code)."""
    if owner or not code:
        return code
    personal = Coupon.objects.filter(code=code, personal=True).exists()
    return code_for_viewer(code, personal=personal, owner=False)
