"""Reads behind the charts of the portal Home (BRD 05: R1 to R4, R14, R17). Staff-safe: no cost and
no profit here (those are in `owner_selectors`).

A sale is an order delivered in the window, at its total, whatever came back later (`SOLD`): a past
month never changes, and returns are shown on their own. (The "Today's sales" card leaves out an
order that already came back in full.) `channel` is "" (all), "online" or "store"."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import CharField, Count, DateField, DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce, ExtractHour, ExtractIsoWeekDay, NullIf, Trunc
from django.db.models.query import QuerySet
from django.utils import timezone

from .models import CustomerReturn, Order, OrderLine, OrderStatus, Payment, ReturnStatus
from .selectors import SIGNED_AMOUNT, annotate_balance

S = OrderStatus
ZERO = Decimal("0.00")
SOLD = (S.DELIVERED, S.PARTIALLY_RETURNED, S.RETURNED)
COLLECTABLE = (S.CONFIRMED, S.SHIPPED, S.READY_FOR_PICKUP)
NOT_BOUGHT = (S.EXPIRED, S.REJECTED, S.CANCELLED, S.CANCELLING)
_BLANK = Value("")
_MONEY = DecimalField(max_digits=12, decimal_places=2)
DUE_AGES = (2, 7)  # days: 0-2, 3-7, 8 and more (BRD 05 R3)


@dataclass(frozen=True)
class Window:
    """[start, end), aware datetimes."""

    start: datetime
    end: datetime
    channel: str = ""

    def on(self, field: str, channel_path: str = "channel") -> Q:
        q = Q(**{f"{field}__gte": self.start, f"{field}__lt": self.end})
        return q & Q(**{channel_path: self.channel}) if self.channel else q


def bucket(field: str, unit: str) -> Trunc:
    """The local day, or the first day of the local month, of a datetime column."""
    return Trunc(field, unit, output_field=DateField())


@dataclass(frozen=True)
class SalesRow:
    bucket: date
    channel: str
    orders: int
    amount: Decimal


def sales(window: Window, unit: str) -> list[SalesRow]:
    """Sales per day (or month) and channel. One query."""
    rows = (
        Order.objects.filter(window.on("delivered_at"), status__in=SOLD)
        .order_by()
        .values("channel", b=bucket("delivered_at", unit))
        .annotate(n=Count("pk"), amount=Sum("total"))
    )
    return [SalesRow(r["b"], r["channel"], r["n"], r["amount"] or ZERO) for r in rows]


def _sold_lines(window: Window) -> QuerySet[OrderLine]:
    return OrderLine.objects.filter(
        window.on("order__delivered_at", "order__channel"), order__status__in=SOLD
    ).order_by()


def pieces_sold(window: Window) -> int:
    return int(_sold_lines(window).aggregate(n=Sum("qty"))["n"] or 0)


def products_sold(window: Window) -> list[dict[str, Any]]:
    """Every product sold in the window with its pieces and its goods revenue (after coupons,
    without delivery), best first. One query; the categories are summed from the same rows."""
    revenue = Sum(F("unit_price") * F("qty") - F("coupon_share"), output_field=_MONEY)
    rows = (
        _sold_lines(window)
        .values(
            product_id=F("variant__product_id"),
            name_it=F("variant__product__name_it"),
            name_en=F("variant__product__name_en"),
            category_id=F("variant__product__category_id"),
            category_it=F("variant__product__category__name_it"),
            category_en=F("variant__product__category__name_en"),
        )
        .annotate(pieces=Sum("qty"), revenue=revenue)
        .order_by("-revenue", "-pieces", "product_id")
    )
    return [dict(r) for r in rows]


def money_received(window: Window) -> list[dict[str, Any]]:
    """What came in less what went back, per method and per person who recorded it (`person_id`
    None: PayPal, recorded by the system). One query."""
    rows = (
        Payment.objects.filter(window.on("created_at", "order__channel"))
        .order_by()
        .values(
            "method",
            person_id=F("recorded_by_id"),
            person=Coalesce(
                NullIf("recorded_by__full_name", _BLANK),
                NullIf("recorded_by__username", _BLANK),
                "recorded_by__email",
                output_field=CharField(),
            ),
        )
        .annotate(amount=Sum(SIGNED_AMOUNT), n=Count("pk"))
    )
    return [dict(r) for r in rows]


def placed_by_status(window: Window) -> dict[str, int]:
    """{status now: orders placed in the window}."""
    rows = (
        Order.objects.filter(window.on("created_at"))
        .order_by()
        .values("status")
        .annotate(n=Count("pk"))
    )
    return {r["status"]: r["n"] for r in rows}


def busy_times(window: Window) -> dict[tuple[int, int], int]:
    """{(weekday 1 = Monday .. 7, hour): orders placed}, without the ones that came to nothing."""
    rows = (
        Order.objects.filter(window.on("created_at"))
        .exclude(status__in=NOT_BOUGHT)
        .order_by()
        .values(d=ExtractIsoWeekDay("created_at"), h=ExtractHour("created_at"))
        .annotate(n=Count("pk"))
    )
    return {(r["d"], r["h"]): r["n"] for r in rows}


def returns_by_reason(window: Window) -> dict[str, int]:
    """{reason: returns asked for in the window}, rejected ones left out."""
    rows = (
        CustomerReturn.objects.filter(window.on("created_at", "order__channel"))
        .exclude(status=ReturnStatus.REJECTED)
        .order_by()
        .values("reason")
        .annotate(n=Count("pk"))
    )
    return {r["reason"]: r["n"] for r in rows}


@dataclass(frozen=True)
class DueAge:
    days_from: int
    days_to: int | None  # None: and older
    orders: int
    amount: Decimal


def dues_by_age(now: datetime | None = None) -> list[DueAge]:
    """The money the "To collect" card shows, by the age of the order. One query."""
    now = now or timezone.now()
    first, second = (now - timedelta(days=d + 1) for d in DUE_AGES)
    bands = {
        "a": Q(created_at__gt=first),
        "b": Q(created_at__lte=first, created_at__gt=second),
        "c": Q(created_at__lte=second),
    }
    wanted: dict[str, Any] = {}
    for key, band in bands.items():
        wanted[f"{key}_n"] = Count("pk", filter=band)
        wanted[f"{key}_sum"] = Sum("balance_due", filter=band)
    row = (
        annotate_balance(Order.objects.filter(status__in=COLLECTABLE))
        .filter(Q(balance_due__gt=0))
        .aggregate(**wanted)
    )
    spans = ((0, DUE_AGES[0]), (DUE_AGES[0] + 1, DUE_AGES[1]), (DUE_AGES[1] + 1, None))
    return [
        DueAge(low, high, row[f"{key}_n"], row[f"{key}_sum"] or ZERO)
        for key, (low, high) in zip(bands, spans, strict=True)
    ]
