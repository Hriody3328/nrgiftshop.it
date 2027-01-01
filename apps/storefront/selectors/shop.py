"""Shop page reads (plan-003 WP2): filters, faceted counts, sorting, "Show more", live search.

Filters AND across groups and OR inside a group. Each facet count applies every filter except its
own group's. M2M filters use `Exists`, never joins, so there are no duplicate rows and no DISTINCT.
Query count does not depend on the number of products: one query for all term names, five count
queries, one query for the rows (the total comes from a window count) and the card prefetches.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Value,
    When,
    Window,
)
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone

from apps.catalogue.models import Category, Occasion, Product, Recipient
from apps.catalogue.public_selectors import new_q, price_from_subquery, public_products
from apps.marketing.models import OfferLine
from apps.marketing.offer_selectors import ActiveOffer, hidden_product_ids
from apps.orders.public_selectors import units_sold_subquery
from apps.stock.selectors.stock import annotate_product_stock

from .cards import ShopCard, shop_cards

PER_PAGE = 30
MAX_PAGE = 10
SORTS = ("featured", "best", "new", "price", "-price")
# bucket -> (low inclusive, high exclusive or None), in euros
PRICE_BUCKETS: dict[str, tuple[int, int | None]] = {
    "0-25": (0, 25),
    "25-50": (25, 50),
    "50-100": (50, 100),
    "100-": (100, None),
}
_BUCKET_LABELS = {"0-25": "€0-25", "25-50": "€25-50", "50-100": "€50-100", "100-": "€100+"}
_OCCASION_THROUGH: Any = Product.occasions.through
_RECIPIENT_THROUGH: Any = Product.recipients.through


@dataclass(frozen=True)
class ShopQuery:
    cats: tuple[str, ...] = ()
    occs: tuple[str, ...] = ()
    pers: tuple[str, ...] = ()
    price: str = ""
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    new: bool = False
    q: str = ""
    sort: str = "featured"
    page: int = 1
    offer: str = ""  # "all", the slug of an active offer, or "" (OF26)

    @property
    def custom_price(self) -> bool:
        return self.min_price is not None or self.max_price is not None

    @property
    def active_filters(self) -> int:
        """Filters in the "Filtri (n)" badge: each ticked option, the price and "new". Not `q`."""
        return (
            len(self.cats)
            + len(self.occs)
            + len(self.pers)
            + (1 if self.price or self.custom_price else 0)
            + (1 if self.new else 0)
            + (1 if self.offer else 0)
        )


@dataclass(frozen=True)
class FacetOption:
    slug: str
    name: str
    count: int
    selected: bool


@dataclass(frozen=True)
class Facets:
    cats: list[FacetOption]
    occs: list[FacetOption]
    pers: list[FacetOption]
    prices: list[FacetOption]
    new_count: int
    offers: list[FacetOption] = field(default_factory=list)  # one per active offer, else empty
    offers_count: int = 0  # products on any active offer ("All offers")


@dataclass(frozen=True)
class ShopResult:
    cards: list[ShopCard]
    total: int
    page: int
    has_next: bool
    facets: Facets | None
    active_filters: int


@dataclass(frozen=True)
class Scope:
    """Per-request facts every count query shares: the products the offers hide (OF24) and the
    clock of the offer filter. Read once per page, never per query."""

    hidden: frozenset[int] = frozenset()
    now: datetime | None = None
    offer_ids: tuple[int, ...] = ()  # the offers `active_offers()` shows: the filter's universe


def current_scope(offers: tuple[ActiveOffer, ...] = ()) -> Scope:
    now = timezone.now()
    return Scope(hidden_product_ids(now), now, tuple(o.id for o in offers))


def _offer_lines(scope: Scope) -> QuerySet[OfferLine]:
    """Lines that make a product "on offer" for the filter and the facets: the same notion as the
    cards, banner and menu (`active_offers`): an offer the shop shows, a running line with qty
    left, an active priced variant / product / category and free stock (on hand - reserved) > 0.
    The OF3 price guard (price changed under the offer) is not checked in SQL: the rare product
    whose only line fails it is still listed, just without an offer price on its card."""
    now = scope.now or timezone.now()
    return OfferLine.objects.filter(
        offer_id__in=scope.offer_ids,
        starts_at__lte=now,
        ends_at__gt=now,
        offer_qty__gt=F("reserved_qty") + F("sold_qty"),
        variant__active=True,
        variant__price__isnull=False,
        variant__product__active=True,
        variant__product__category__active=True,
        variant__stock__on_hand__gt=F("variant__stock__reserved"),
    )


def _lang(lang: str) -> str:
    """Only "it" or "en" may reach a field name."""
    return "en" if lang == "en" else "it"


def _search_q(text: str) -> Q:
    return (
        Q(name_it__icontains=text)
        | Q(name_en__icontains=text)
        | Q(short_it__icontains=text)
        | Q(short_en__icontains=text)
        | Q(category__name_it__icontains=text)
        | Q(category__name_en__icontains=text)
    )


def _sort_name(lang: str) -> Coalesce:
    """Name in `lang`, falling back to the Italian one when the translation is empty."""
    return Coalesce(NullIf(f"name_{_lang(lang)}", Value("")), "name_it")


def _with_price(qs: QuerySet[Product]) -> QuerySet[Product]:
    if "price_from" in qs.query.annotations:
        return qs
    return qs.annotate(price_from=price_from_subquery())


def listed_products(scope: Scope) -> QuerySet[Product]:
    """Public products minus the ones a sold-out offer hides (OF24)."""
    qs = public_products()
    return qs.exclude(pk__in=scope.hidden) if scope.hidden else qs


def _filtered(
    query: ShopQuery, skip: frozenset[str] = frozenset(), scope: Scope = Scope()
) -> QuerySet[Product]:
    """Public products with the search and every filter except the groups named in `skip`
    (`cat`, `occ`, `per`, `price`, `new`, `offer`)."""
    qs = listed_products(scope)
    if query.offer and "offer" not in skip:
        lines = _offer_lines(scope).filter(product_id=OuterRef("pk"))
        if query.offer != "all":
            lines = lines.filter(offer__slug=query.offer)
        qs = qs.filter(Exists(lines))
    if query.q:
        qs = qs.filter(_search_q(query.q))
    if query.cats and "cat" not in skip:
        qs = qs.filter(category__slug__in=query.cats)
    if query.occs and "occ" not in skip:
        qs = qs.filter(
            Exists(
                _OCCASION_THROUGH.objects.filter(
                    product_id=OuterRef("pk"), occasion__slug__in=query.occs
                )
            )
        )
    if query.pers and "per" not in skip:
        qs = qs.filter(
            Exists(
                _RECIPIENT_THROUGH.objects.filter(
                    product_id=OuterRef("pk"), recipient__slug__in=query.pers
                )
            )
        )
    if "price" not in skip:
        if query.custom_price:
            qs = _with_price(qs)
            if query.min_price is not None:
                qs = qs.filter(price_from__gte=query.min_price)  # type: ignore[misc]
            if query.max_price is not None:
                qs = qs.filter(price_from__lte=query.max_price)  # type: ignore[misc]
        elif query.price in PRICE_BUCKETS:
            low, high = PRICE_BUCKETS[query.price]
            qs = _with_price(qs).filter(price_from__gte=low)  # type: ignore[misc]
            if high is not None:
                qs = qs.filter(price_from__lt=high)  # type: ignore[misc]
    if query.new and "new" not in skip:
        qs = qs.filter(new_q())
    return qs.order_by()


def _ordered(qs: QuerySet[Product], query: ShopQuery, lang: str) -> QuerySet[Product]:
    """Sort order. Sold-out products go last for `featured` and `best` (plan Approach 6)."""
    qs = qs.annotate(
        sort_name=_sort_name(lang),
        rank_new=Case(When(new_q(), then=Value(1)), default=Value(0), output_field=IntegerField()),
        rank_sold_out=Case(
            When(stock_available__lte=0, then=Value(1)),
            default=Value(0),
            output_field=IntegerField(),
        ),
    )
    if query.sort in {"featured", "best"}:
        qs = qs.annotate(sold_90d=Coalesce(units_sold_subquery(90), 0))
        if query.sort == "best":
            return qs.order_by(
                "rank_sold_out", "-is_bestseller_pin", "-sold_90d", "sort_name", "id"
            )
        return qs.order_by(
            "rank_sold_out", "-is_bestseller_pin", "-rank_new", "-sold_90d", "sort_name", "id"
        )
    if query.sort == "new":
        return qs.order_by("-rank_new", "-created_at", "id")
    qs = _with_price(qs)
    if query.sort == "-price":
        return qs.order_by("-price_from", "sort_name", "id")  # type: ignore[misc]
    return qs.order_by("price_from", "sort_name", "id")  # type: ignore[misc]


def _term_names(
    lang: str,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str]]]:
    """(slug, name) of the active categories, the occasions and the recipients, in order: one
    UNION query. Names fall back from the translation to Italian."""
    cols = ("slug", "name_it", "name_en", "sort", "id")

    def part(model: Any, kind: str, **flt: Any) -> QuerySet[Any]:
        return (
            model.objects.filter(**flt)
            .order_by()
            .annotate(kind=Value(kind))
            .values_list("kind", *cols)
        )

    rows = part(Category, "cat", active=True).union(
        part(Occasion, "occ"), part(Recipient, "per"), all=True
    )
    grouped: dict[str, list[tuple[int, int, str, str]]] = {"cat": [], "occ": [], "per": []}
    for kind, slug, name_it, name_en, sort, pk in rows:
        name = (name_en if _lang(lang) == "en" else name_it) or name_it
        grouped[kind].append((sort, pk, slug, name))
    ordered = {k: [(s, n) for _, _, s, n in sorted(v)] for k, v in grouped.items()}
    return ordered["cat"], ordered["occ"], ordered["per"]


def _offer_options(
    query: ShopQuery, lang: str, scope: Scope, offers: tuple[ActiveOffer, ...]
) -> tuple[list[FacetOption], int]:
    """One option per active offer with its product count (the other filters applied), plus the
    "All offers" count. One query, and none while no offer is active."""
    if not offers:
        return [], 0
    rows = (
        _offer_lines(scope)
        .filter(product_id__in=_filtered(query, frozenset({"offer"}), scope).values("pk"))
        .values_list("offer__slug")
        .annotate(n=Count("product_id", distinct=True))
    )
    counts = dict(rows)
    options = [
        FacetOption(o.slug, o.title(lang), counts.get(o.slug, 0), query.offer == o.slug)
        for o in offers
    ]
    return options, sum(o.count for o in options)


def price_bucket_counts(qs: QuerySet[Product]) -> dict[str, int]:
    """Products of `qs` per price bucket, by their lowest price (one query)."""
    found = _with_price(qs).aggregate(
        **{
            f"b{i}": Count(
                "pk",
                filter=Q(price_from__gte=low) & (Q(price_from__lt=high) if high else Q()),
            )
            for i, (low, high) in enumerate(PRICE_BUCKETS.values())
        }
    )
    return {slug: found[f"b{i}"] or 0 for i, slug in enumerate(PRICE_BUCKETS)}


def _facets(query: ShopQuery, lang: str, scope: Scope, offers: tuple[ActiveOffer, ...]) -> Facets:
    """Faceted counts: 5 queries (+1 for the term names, +1 while an offer is active), each
    ignoring its own group's filter."""
    cat_counts = dict(
        _filtered(query, frozenset({"cat"}), scope)
        .values_list("category__slug")
        .annotate(n=Count("pk"))
    )
    occ_counts = dict(
        _OCCASION_THROUGH.objects.filter(
            product_id__in=_filtered(query, frozenset({"occ"}), scope).values("pk")
        )
        .values_list("occasion__slug")
        .annotate(n=Count("product_id"))
    )
    per_counts = dict(
        _RECIPIENT_THROUGH.objects.filter(
            product_id__in=_filtered(query, frozenset({"per"}), scope).values("pk")
        )
        .values_list("recipient__slug")
        .annotate(n=Count("product_id"))
    )
    bucket_counts = price_bucket_counts(_filtered(query, frozenset({"price"}), scope))
    new_count = _filtered(query, frozenset({"new"}), scope).filter(new_q()).count()
    offer_options, offers_count = _offer_options(query, lang, scope, offers)

    cats, occs, pers = _term_names(lang)

    def options(
        terms: list[tuple[str, str]], counts: dict[str, int], chosen: tuple[str, ...]
    ) -> list[FacetOption]:
        return [FacetOption(s, n, counts.get(s, 0), s in chosen) for s, n in terms]

    prices = [
        FacetOption(
            slug,
            _BUCKET_LABELS[slug],
            bucket_counts[slug],
            query.price == slug and not query.custom_price,
        )
        for slug in PRICE_BUCKETS
    ]
    return Facets(
        cats=options(cats, cat_counts, query.cats),
        occs=options(occs, occ_counts, query.occs),
        pers=options(pers, per_counts, query.pers),
        prices=prices,
        new_count=new_count,
        offers=offer_options,
        offers_count=offers_count,
    )


def shop_page(
    query: ShopQuery,
    *,
    lang: str,
    only_page: bool = False,
    offers: tuple[ActiveOffer, ...] = (),
) -> ShopResult:
    """Cards for `query`. A full render holds the first `page * PER_PAGE` cards, so a reload or
    the back button keeps the position; `only_page=True` holds just the cards of `page` and skips
    the facets (the "Show more" request)."""
    lang = _lang(lang)
    page = min(max(query.page, 1), MAX_PAGE)
    start = (page - 1) * PER_PAGE if only_page else 0
    stop = page * PER_PAGE
    scope = current_scope(offers)
    qs = annotate_product_stock(_filtered(query, scope=scope))
    qs = _ordered(qs, query, lang).annotate(total_rows=Window(Count("pk")))
    window = qs[start:stop]
    products = list(window)  # evaluates once; `shop_cards` reuses the cached rows
    total = int(getattr(products[0], "total_rows", 0)) if products else 0
    cards = shop_cards(window, lang=lang)
    return ShopResult(
        cards=cards,
        total=total,
        page=page,
        has_next=bool(total) and page < MAX_PAGE and total > stop,
        facets=None if only_page else _facets(query, lang, scope, offers),
        active_filters=query.active_filters,
    )


def suggest(q: str, *, lang: str, limit: int = 5) -> list[ShopCard]:
    """Top products for the header search (2+ characters): names that start with `q` first."""
    lang = _lang(lang)
    q = q.strip()
    if len(q) < 2:
        return []
    starts = Case(
        When(**{f"name_{lang}__istartswith": q}, then=Value(0)),
        default=Value(1),
        output_field=IntegerField(),
    )
    qs = (
        annotate_product_stock(listed_products(current_scope()).filter(_search_q(q)))
        .annotate(rank_start=starts, sort_name=_sort_name(lang))
        .order_by("rank_start", "sort_name", "id")[:limit]
    )
    return shop_cards(qs, lang=lang)
