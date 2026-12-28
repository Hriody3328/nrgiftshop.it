"""Reads of the price change log (plan-029 C, D): what `services.prices` logged, with the names of
today. The log is append-only and a row written before the source was recorded stays as it is:
nothing is guessed. Owner only at the views."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import ActivityLog

from .models import Product, Variant
from .services.prices import PRICE_CHANGED, PRICE_SOURCES

NOT_RECORDED = "unknown"
SOURCES = (*PRICE_SOURCES, NOT_RECORDED)
_OBJECT = "catalogue.product"


@dataclass(frozen=True)
class Filters:
    product_id: int | None = None
    date_from: date | None = None
    date_to: date | None = None
    source: str = ""  # one of SOURCES
    actor_id: int | None = None
    by_system: bool = False


@dataclass(frozen=True)
class PriceChange:
    at: datetime
    by: str  # "" = the system
    product_id: int | None  # None: the product is gone
    product_it: str
    product_en: str
    labels: dict[str, str]  # v1_it, v1_en, v2_it, v2_en; empty for a one-variant product
    sku: str
    old: Decimal | None
    new: Decimal | None
    compare_old: Decimal | None
    compare_new: Decimal | None
    source: str  # one of SOURCES
    purchase_id: int | None
    purchase_number: str

    @property
    def price_changed(self) -> bool:
        return self.old != self.new

    @property
    def compare_changed(self) -> bool:
        return self.compare_old != self.compare_new


def _midnight(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min))


def _source_q(source: str) -> Q:
    no_source = ~Q(data__has_key="source")
    if source == "bulk":  # logged as bulk before the source existed
        return Q(data__source__kind="bulk") | (no_source & Q(data__bulk=True))
    if source == NOT_RECORDED:
        return no_source & ~Q(data__contains={"bulk": True})
    return Q(data__source__kind=source)


def price_changes(f: Filters) -> QuerySet[ActivityLog]:
    """The matching log rows, newest first. Page it, then `describe` the page."""
    rows = ActivityLog.objects.filter(action=PRICE_CHANGED).order_by("-at", "-id")
    if f.product_id is not None:
        rows = rows.filter(object_type=_OBJECT, object_id=str(f.product_id))
    if f.date_from:
        rows = rows.filter(at__gte=_midnight(f.date_from))
    if f.date_to:
        rows = rows.filter(at__lt=_midnight(f.date_to + timedelta(days=1)))
    if f.source in SOURCES:
        rows = rows.filter(_source_q(f.source))
    if f.by_system:
        rows = rows.filter(actor__isnull=True)
    elif f.actor_id is not None:
        rows = rows.filter(actor_id=f.actor_id)
    return rows.select_related("actor")


def _money(value: Any) -> Decimal | None:
    try:
        return None if value in (None, "") else Decimal(str(value))
    except InvalidOperation:
        return None


def _source(data: dict[str, Any]) -> tuple[str, int | None, str]:
    source = data.get("source")
    if isinstance(source, dict):
        kind = source.get("kind")
        if isinstance(kind, str) and kind in PRICE_SOURCES:
            ref_id, ref = source.get("ref_id"), source.get("ref")
            if kind == "purchase" and isinstance(ref_id, int) and ref:
                return kind, ref_id, str(ref)
            return kind, None, ""
        return NOT_RECORDED, None, ""
    return ("bulk" if data.get("bulk") else NOT_RECORDED), None, ""


def describe(entries: Iterable[ActivityLog]) -> list[PriceChange]:
    """The rows with the product's and the variant's names of today (two queries for all). A
    deleted variant keeps the SKU it was logged with."""
    entries = list(entries)
    product_ids = {int(e.object_id) for e in entries if e.object_id.isdigit()}
    variant_ids = {v for e in entries if isinstance(v := (e.data or {}).get("variant_id"), int)}
    products = {
        p["id"]: p
        for p in Product.objects.filter(pk__in=product_ids).values("id", "name_it", "name_en")
    }
    variants: dict[Any, dict[str, Any]] = {
        v["id"]: dict(v)
        for v in Variant.objects.filter(pk__in=variant_ids).values(
            "id",
            "sku",
            "value1__value_it",
            "value1__value_en",
            "value2__value_it",
            "value2__value_en",
        )
    }
    out = []
    for e in entries:
        data: dict[str, Any] = e.data or {}
        product = products.get(int(e.object_id)) if e.object_id.isdigit() else None
        variant = variants.get(data.get("variant_id"), {})
        kind, purchase_id, number = _source(data)
        out.append(
            PriceChange(
                at=e.at,
                by=(e.actor.full_name or e.actor.email) if e.actor else "",
                product_id=product["id"] if product else None,
                product_it=product["name_it"] if product else "",
                product_en=product["name_en"] if product else "",
                labels={
                    f"v{n}_{lang}": variant.get(f"value{n}__value_{lang}") or ""
                    for n in (1, 2)
                    for lang in ("it", "en")
                },
                sku=variant.get("sku") or str(data.get("sku") or ""),
                old=_money(data.get("old")),
                new=_money(data.get("new")),
                compare_old=_money(data.get("compare_at_old")),
                compare_new=_money(data.get("compare_at_new")),
                source=kind,
                purchase_id=purchase_id,
                purchase_number=number,
            )
        )
    return out


def last_changes(product_id: int, limit: int = 10) -> list[PriceChange]:
    return describe(price_changes(Filters(product_id=product_id))[:limit])


def people() -> list[dict[str, Any]]:
    """{id, name} of everyone who changed a price."""
    ids = (
        ActivityLog.objects.filter(action=PRICE_CHANGED, actor__isnull=False)
        .order_by()
        .values("actor_id")
        .distinct()
    )
    users = User.objects.filter(pk__in=ids).order_by("full_name", "email", "pk")
    return [
        {"id": pk, "name": name or email}
        for pk, name, email in users.values_list("pk", "full_name", "email")
    ]
