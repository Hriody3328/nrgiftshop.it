"""Reads for offers (plan-010): the storefront prices, the shop banner / strip / menu data, the
hidden-product rule and the portal screens (list, counts, R18 detail, form pickers). No writes, no
business rules beyond the derived status and the offer price of `offer_rules`.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db.models import Count, F, Q, QuerySet, Sum
from django.utils import timezone

from apps.catalogue.models import Product, Variant
from apps.stock.selectors.stock import available_for

from . import offer_rules
from .offer_facts import active_lines
from .offer_models import Offer, OfferLine, OfferUseState

PICK_LIMIT = 20
CATEGORY_LIMIT = 50
STATUSES = ("active", "scheduled", "ended")


def display_status(starts_at: datetime, ends_at: datetime, now: datetime) -> str:
    """OF1: "scheduled" / "active" / "ended". Never stored."""
    return offer_rules.status_at(starts_at, ends_at, now)


# --- storefront ------------------------------------------------------------------------------
@dataclass(frozen=True)
class OfferPrice:
    """The offer price of one variant for the shop cards, product page and portal products table
    (OF25). `list_price` is the normal price the discount is based on; `left` is the units that
    still get the offer price (offer qty left, capped by free stock)."""

    variant_id: int
    offer_id: int
    offer_slug: str
    title_it: str
    title_en: str
    price: Decimal
    list_price: Decimal
    pct: int
    left: int
    ends_at: datetime
    max_per_order: int | None

    def title(self, lang: str) -> str:
        return self.title_en if lang == "en" else self.title_it


_PRICE_FIELDS = (
    "variant_id", "offer_id", "offer__slug", "offer__title_it", "offer__title_en", "discount_type",
    "value", "offer_qty", "reserved_qty", "sold_qty", "ends_at", "offer__max_qty_per_order",
    "variant__price", "variant__stock__on_hand", "variant__stock__reserved",
)  # fmt: skip


def _price_of(row: dict[str, Any]) -> OfferPrice | None:
    """One line row -> its OfferPrice, or None when it does not apply: no price, the OF3 guard
    (price changed under the offer), or nothing left (offer qty or free stock)."""
    base = row["variant__price"]
    if base is None:
        return None
    offered = offer_rules.offer_price(base, row["discount_type"], row["value"])
    if not offer_rules.usable(base, offered):
        return None
    free = (row["variant__stock__on_hand"] or 0) - (row["variant__stock__reserved"] or 0)
    left = min(row["offer_qty"] - row["reserved_qty"] - row["sold_qty"], free)
    if left <= 0:
        return None
    return OfferPrice(
        variant_id=row["variant_id"],
        offer_id=row["offer_id"],
        offer_slug=row["offer__slug"],
        title_it=row["offer__title_it"],
        title_en=row["offer__title_en"],
        price=offered,
        list_price=base,
        pct=offer_rules.pct_of(base, offered),
        left=left,
        ends_at=row["ends_at"],
        max_per_order=row["offer__max_qty_per_order"],
    )


def offer_prices(variant_ids: Iterable[int], now: datetime | None = None) -> dict[int, OfferPrice]:
    """OF25: ONE query (the facts loader's rows plus price and free stock) for a whole page.
    A variant with nothing left, no stock or no valid price is simply absent."""
    ids = list(dict.fromkeys(variant_ids))
    if not ids:
        return {}
    now = now or timezone.now()
    found = (_price_of(row) for row in active_lines(ids, now).values(*_PRICE_FIELDS))
    return {p.variant_id: p for p in found if p is not None}


@dataclass(frozen=True)
class ActiveOffer:
    """An Active offer that still has something to sell (A8): the data of the menu dot, the filter,
    the strip, the shop banner and the hero."""

    id: int
    slug: str
    title_it: str
    title_en: str
    subtitle_it: str
    subtitle_en: str
    priority: int
    ends_at: datetime
    max_pct: int
    banner_desktop_url: str
    banner_mobile_url: str

    def title(self, lang: str) -> str:
        return self.title_en if lang == "en" else self.title_it

    def subtitle(self, lang: str) -> str:
        return self.subtitle_en if lang == "en" else self.subtitle_it


def _image_url(name: str | None) -> str:
    if not name:
        return ""
    return str(Offer._meta.get_field("banner_desktop").storage.url(name))


def active_offers(now: datetime | None = None) -> tuple[ActiveOffer, ...]:
    """Offers whose window holds `now` and that have at least one line with qty left, free stock
    and a valid price. ONE query. Ordered priority desc, ends_at asc, id (OF26, OF27)."""
    now = now or timezone.now()
    rows = (
        OfferLine.objects.filter(
            starts_at__lte=now,
            ends_at__gt=now,
            offer_qty__gt=F("reserved_qty") + F("sold_qty"),
            variant__active=True,
            variant__product__active=True,
            variant__product__category__active=True,
        )
        .values(
            *_PRICE_FIELDS, "offer__subtitle_it", "offer__subtitle_en", "offer__priority",
            "offer__banner_desktop", "offer__banner_mobile", "offer__ends_at",
        )
        .order_by("offer_id", "pk")
    )  # fmt: skip
    best: dict[int, int] = {}
    meta: dict[int, dict[str, Any]] = {}
    for row in rows:
        price = _price_of(row)
        if price is None:
            continue
        best[price.offer_id] = max(best.get(price.offer_id, 0), price.pct)
        meta.setdefault(price.offer_id, row)
    found = [
        ActiveOffer(
            id=offer_id,
            slug=row["offer__slug"],
            title_it=row["offer__title_it"],
            title_en=row["offer__title_en"],
            subtitle_it=row["offer__subtitle_it"],
            subtitle_en=row["offer__subtitle_en"],
            priority=row["offer__priority"],
            ends_at=row["offer__ends_at"],
            max_pct=best[offer_id],
            banner_desktop_url=_image_url(row["offer__banner_desktop"]),
            banner_mobile_url=_image_url(row["offer__banner_mobile"]),
        )
        for offer_id, row in meta.items()
    ]
    found.sort(key=lambda o: (-o.priority, o.ends_at, o.id))
    return tuple(found)


def hidden_product_ids(now: datetime | None = None) -> frozenset[int]:
    """OF24: products left out of listings: their offer has `hide_when_sold_out` and EVERY
    buyable variant sits on that offer with nothing left. At most two queries (none when no
    running offer hides)."""
    now = now or timezone.now()
    lines = list(
        OfferLine.objects.filter(
            starts_at__lte=now, ends_at__gt=now, offer__hide_when_sold_out=True
        ).values_list("product_id", "variant_id", "offer_qty", "reserved_qty", "sold_qty")
    )
    if not lines:
        return frozenset()
    sold_out: dict[int, set[int]] = defaultdict(set)
    for product_id, variant_id, qty, reserved, sold in lines:
        if qty - reserved - sold <= 0:
            sold_out[product_id].add(variant_id)
    if not sold_out:
        return frozenset()
    buyable: dict[int, set[int]] = defaultdict(set)
    for product_id, variant_id in Variant.objects.filter(
        product_id__in=list(sold_out), active=True, price__isnull=False
    ).values_list("product_id", "pk"):
        buyable[product_id].add(variant_id)
    return frozenset(p for p, sold_set in sold_out.items() if buyable[p] and buyable[p] <= sold_set)


@dataclass(frozen=True)
class ProductOffer:
    offer_id: int
    slug: str
    title_it: str
    title_en: str
    max_pct: int
    ends_at: datetime


def offer_for_product(product_id: int, now: datetime | None = None) -> ProductOffer | None:
    """The product-edit note "On offer: Natale -20 % until 24/12": the running offer a product's
    variants are in (one at most, A4), with the best percentage. ONE query."""
    now = now or timezone.now()
    rows = OfferLine.objects.filter(
        product_id=product_id, starts_at__lte=now, ends_at__gt=now
    ).values(
        "offer_id", "offer__slug", "offer__title_it", "offer__title_en", "ends_at",
        "discount_type", "value", "variant__price",
    )  # fmt: skip
    found: ProductOffer | None = None
    for row in rows:
        base = row["variant__price"]
        if base is None:
            continue
        offered = offer_rules.offer_price(base, row["discount_type"], row["value"])
        if not offer_rules.usable(base, offered):
            continue
        pct = offer_rules.pct_of(base, offered)
        if found is None or pct > found.max_pct:
            found = ProductOffer(
                row["offer_id"], row["offer__slug"], row["offer__title_it"],
                row["offer__title_en"], pct, row["ends_at"],
            )  # fmt: skip
    return found


# --- portal: list ----------------------------------------------------------------------------
def _status_filters(now: datetime) -> dict[str, Q]:
    """The ONE definition of the three list filters (the counts reuse it)."""
    return {
        "active": Q(starts_at__lte=now, ends_at__gt=now),
        "scheduled": Q(starts_at__gt=now),
        "ended": Q(ends_at__lte=now),
    }


def _search_q(q: str) -> Q:
    term = q.strip()
    if not term:
        return Q()
    return Q(title_it__icontains=term) | Q(title_en__icontains=term) | Q(slug__icontains=term)


def offer_list(*, q: str = "", status: str = "", now: datetime | None = None) -> QuerySet[Offer]:
    """ONE query for the whole list. Annotations: `line_count`, `offer_qty_total`,
    `reserved_total`, `sold_total`. Newest start first; the caller paginates."""
    now = now or timezone.now()
    qs: Any = Offer.objects.annotate(
        line_count=Count("lines"),
        offer_qty_total=Sum("lines__offer_qty"),
        reserved_total=Sum("lines__reserved_qty"),
        sold_total=Sum("lines__sold_qty"),
    ).filter(_search_q(q))
    flt = _status_filters(now).get(status)
    if flt is not None:
        qs = qs.filter(flt)
    return qs.order_by("-starts_at", "-id")


def offer_status_counts(*, q: str = "", now: datetime | None = None) -> dict[str, int]:
    """How many offers each list filter holds for this search: {"": all, "active": n, ...}.
    ONE aggregate query built from the same filters as `offer_list` (a test keeps them equal)."""
    now = now or timezone.now()
    filters = _status_filters(now)
    row = Offer.objects.filter(_search_q(q)).aggregate(
        all=Count("pk"), **{k: Count("pk", filter=f) for k, f in filters.items()}
    )
    return {"": int(row["all"]), **{k: int(row[k]) for k in filters}}


# --- portal: detail (R18) --------------------------------------------------------------------
@dataclass(frozen=True)
class DetailLine:
    line_id: int
    variant_id: int
    product_id: int
    product_name: str
    variant_label: str
    sku: str
    price: Decimal | None  # the normal price today
    offer_price: Decimal | None  # None when the price changed so the offer no longer applies
    pct: int
    discount_type: str
    value: Decimal
    offer_qty: int
    reserved: int
    sold: int
    left: int
    has_uses: bool
    margin: Decimal | None  # owner only (A7); None when not asked for
    product_name_en: str = ""  # the portal shows English names (D0012); Italian when empty
    variant_label_en: str = ""
    thumb_url: str = ""  # the variant's photo, else the product's first one


@dataclass(frozen=True)
class OfferDetail:
    offer: Offer
    status: str
    lines: tuple[DetailLine, ...]
    offer_qty: int
    reserved: int
    sold: int
    left: int
    margin: Decimal | None
    has_uses: bool  # any OfferUse row: the offer can only be duplicated, not deleted
    loaded_at: str  # pass back as `loaded_at` (the stale guard) after `datetime.fromisoformat`


def variant_label(variant: Variant) -> str:
    return " / ".join(v.value_it for v in (variant.value1, variant.value2) if v is not None)


def _label_en(variant: Variant) -> str:
    return " / ".join(v.value_en or v.value_it for v in (variant.value1, variant.value2) if v)


def _image_thumb(image: Any) -> str:
    return image.thumb.url if image and image.thumb else ""


def _thumb_url(variant: Variant) -> str:
    return _image_thumb(variant.image or next(iter(variant.product.images.all()), None))


def offer_detail(
    offer_id: int, *, include_margin: bool = False, now: datetime | None = None
) -> OfferDetail | None:
    """R18 (OF32): per line offer qty / reserved / sold / left, and with `include_margin` (owner
    only) the margin = sum of `OrderLineCost.profit` of the consumed uses (A7). 3 queries."""
    now = now or timezone.now()
    offer = Offer.objects.filter(pk=offer_id).first()
    if offer is None:
        return None
    annotations: dict[str, Any] = {"use_count": Count("uses")}
    if include_margin:
        annotations["margin"] = Sum(
            "uses__order_line__cost_row__profit",
            filter=Q(uses__state=OfferUseState.CONSUMED),
        )
    lines = (
        OfferLine.objects.filter(offer=offer)
        .select_related("variant__product", "variant__value1", "variant__value2", "variant__image")
        .prefetch_related("variant__product__images")
        .annotate(**annotations)
        .order_by("variant__product__name_it", "variant_id")
    )
    rows: list[DetailLine] = []
    for ln in lines:
        base = ln.variant.price
        offered = offer_rules.offer_price(base, ln.discount_type, ln.value) if base else None
        usable = base is not None and offered is not None and offer_rules.usable(base, offered)
        margin = (getattr(ln, "margin", None) or Decimal("0.00")) if include_margin else None
        rows.append(
            DetailLine(
                line_id=ln.pk,
                variant_id=ln.variant_id,
                product_id=ln.product_id,
                product_name=ln.variant.product.name_it,
                variant_label=variant_label(ln.variant),
                sku=ln.variant.sku,
                price=base,
                offer_price=offered if usable else None,
                pct=offer_rules.pct_of(base, offered) if usable and base and offered else 0,
                discount_type=ln.discount_type,
                value=ln.value,
                offer_qty=ln.offer_qty,
                reserved=ln.reserved_qty,
                sold=ln.sold_qty,
                left=ln.left,
                has_uses=ln.use_count > 0,  # type: ignore[attr-defined]
                margin=margin,
                product_name_en=ln.variant.product.name_en or ln.variant.product.name_it,
                variant_label_en=_label_en(ln.variant),
                thumb_url=_thumb_url(ln.variant),
            )
        )
    return OfferDetail(
        offer=offer,
        status=display_status(offer.starts_at, offer.ends_at, now),
        lines=tuple(rows),
        offer_qty=sum(r.offer_qty for r in rows),
        reserved=sum(r.reserved for r in rows),
        sold=sum(r.sold for r in rows),
        left=sum(r.left for r in rows),
        margin=sum((r.margin or Decimal("0.00") for r in rows), Decimal("0.00"))
        if include_margin
        else None,
        has_uses=any(r.has_uses for r in rows),
        loaded_at=offer.updated_at.isoformat(),
    )


# --- portal: form pickers --------------------------------------------------------------------
@dataclass(frozen=True)
class PickVariant:
    variant_id: int
    label: str  # "" for a product without options
    sku: str
    price: Decimal
    available: int  # free stock: the most the offer qty may be (OF4)
    inactive: bool = False  # only listed for an offer's existing line (edit form)
    label_en: str = ""


@dataclass(frozen=True)
class PickProduct:
    product_id: int
    name: str
    category_name: str
    variants: tuple[PickVariant, ...]
    name_en: str = ""
    thumb_url: str = ""  # the product's first photo


def pick_products(
    products: QuerySet[Product], *, include_variant_ids: Iterable[int] = ()
) -> list[PickProduct]:
    """Products with their active, priced variants and free stock: 4 queries in all.
    `include_variant_ids` adds those variants even when inactive / unpriced (an offer's existing
    lines on the edit form)."""
    found = list(products.select_related("category").prefetch_related("images"))
    if not found:
        return []
    extra = list(include_variant_ids)
    buyable = Q(active=True, price__isnull=False)
    variants = list(
        Variant.objects.filter(Q(product__in=found) & (buyable | Q(pk__in=extra))).select_related(
            "value1", "value2"
        )
    )
    free = available_for(v.pk for v in variants)
    by_product: dict[int, list[PickVariant]] = defaultdict(list)
    for v in variants:
        by_product[v.product_id].append(
            PickVariant(
                v.pk, variant_label(v), v.sku, v.price or Decimal("0.00"), free.get(v.pk, 0),
                inactive=not (v.active and v.price is not None), label_en=_label_en(v),
            )
        )  # fmt: skip
    return [
        PickProduct(
            p.pk,
            p.name_it,
            p.category.name_it,
            tuple(by_product.get(p.pk, ())),
            name_en=p.name_en or p.name_it,
            thumb_url=_image_thumb(next(iter(p.images.all()), None)),
        )
        for p in found
    ]


def _active_products() -> QuerySet[Product]:
    return Product.objects.filter(active=True).order_by("name_it", "id")


def product_lines(product_id: int) -> PickProduct | None:
    """One product block for the form (`/lines/product/<id>/`). None: unknown or inactive."""
    found = pick_products(_active_products().filter(pk=product_id))
    return found[0] if found else None


def category_lines(category_id: int, limit: int = CATEGORY_LIMIT) -> list[PickProduct]:
    """ "Add a whole category" (A18): at most `limit` (50) active products of the category."""
    qs = _active_products().filter(category_id=category_id)[: min(limit, CATEGORY_LIMIT)]
    return pick_products(qs)


def search_products(q: str, limit: int = PICK_LIMIT) -> list[PickProduct]:
    """Product search for the picker: at least 2 characters, at most `limit` (20)."""
    term = q.strip()
    if len(term) < 2:
        return []
    qs = _active_products().filter(Q(name_it__icontains=term) | Q(name_en__icontains=term))
    return pick_products(qs[: min(limit, PICK_LIMIT)])
