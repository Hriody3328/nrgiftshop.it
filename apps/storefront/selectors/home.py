"""Data for the home page (F1). Fixed query count, no per-card queries.

New arrivals: `is_new` first, then newest. "I più amati": pins, then units sold in the last 90 days,
then newest (so a shop with no sales yet still fills the row). Sold-out products go last in both.
The gift finder links to the shop filters: for whom and price, only choices with products.
"""

from dataclasses import dataclass, field
from datetime import datetime

from django.db.models import Case, IntegerField, QuerySet, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.catalogue.models import Product
from apps.catalogue.public_selectors import (
    Term,
    new_q,
    public_products,
    public_terms,
    with_card_related,
)
from apps.content import banner_rules
from apps.content.presenter import HomeBanners, home_views
from apps.content.selectors import live_banners
from apps.marketing.offer_selectors import ActiveOffer, active_offers, hidden_product_ids
from apps.orders.public_selectors import units_sold_subquery
from apps.stock.selectors.stock import annotate_product_stock

from .cards import ShopCard, build_cards, load_products, shop_cards
from .offer import HeroOffer, hero_finish, hero_offer, hero_plan
from .shop import PRICE_BUCKETS, price_bucket_counts

NEW_COUNT = 12
BEST_COUNT = 12
OCCASION_TILES = 6
NEW_TABS = 4


@dataclass(frozen=True)
class NewBlock:
    """The "Novità" block: tab chips, the active tab ("" = all) and its cards."""

    tabs: list[Term]
    active: str
    cards: list[ShopCard]


@dataclass(frozen=True)
class Budget:
    """One price choice of the gift finder: the `price` value of the shop and its limits in euros
    (`low` = 0: up to `high`; `high` = None: from `low` up)."""

    slug: str
    low: int
    high: int | None
    count: int


@dataclass(frozen=True)
class HomeSections:
    categories: list[Term]
    new: NewBlock
    best_cards: list[ShopCard]
    occasions: list[Term]
    offer: HeroOffer | None = None
    recipients: list[Term] = field(default_factory=list)
    budgets: list[Budget] = field(default_factory=list)

    @property
    def gift_box(self) -> Term | None:
        """The "box-regalo" category when it exists and has public products."""
        return banner_rules.gift_box(self.categories)

    @property
    def empty(self) -> bool:
        """No public product at all: the page shows "the shop opens soon"."""
        return (
            not self.new.cards and not self.best_cards and not any(c.count for c in self.categories)
        )


def _listed(hidden: frozenset[int]) -> QuerySet[Product]:
    """Public products minus the ones a sold-out offer hides (OF24)."""
    qs = public_products()
    return qs.exclude(pk__in=hidden) if hidden else qs


def _out_last() -> Case:
    """1 for a sold-out product (after `annotate_product_stock`): sorts it behind the others."""
    return Case(When(stock_available__lte=0, then=1), default=0, output_field=IntegerField())


def _new_qs(cat_slug: str, hidden: frozenset[int]) -> QuerySet[Product]:
    qs = _listed(hidden).filter(new_q())
    if cat_slug:
        qs = qs.filter(category__slug=cat_slug)
    return (
        annotate_product_stock(with_card_related(qs))
        .annotate(out_last=_out_last())
        .order_by("out_last", "-is_new", "-created_at", "-id")
    )


def _new_parts(
    cat_slug: str, categories: list[Term], hidden: frozenset[int]
) -> tuple[list[Term], str, QuerySet[Product]]:
    """Tabs = "all" plus the first NEW_TABS categories (by sort) that have new products; the
    active tab ("" = all; an unknown slug falls back to it) and the query of its products."""
    with_new = set(_listed(hidden).filter(new_q()).values_list("category_id", flat=True))
    tabs = [c for c in categories if c.id in with_new][:NEW_TABS]
    active = cat_slug if any(t.slug == cat_slug for t in tabs) else ""
    return tabs, active, _new_qs(active, hidden)[:NEW_COUNT]


def new_block(
    lang: str,
    cat_slug: str = "",
    categories: list[Term] | None = None,
    hidden: frozenset[int] | None = None,
) -> NewBlock:
    categories = public_terms("category") if categories is None else categories
    hidden = hidden_product_ids() if hidden is None else hidden
    tabs, active, qs = _new_parts(cat_slug, categories, hidden)
    return NewBlock(tabs=tabs, active=active, cards=shop_cards(qs, lang=lang))


def _best_qs(hidden: frozenset[int]) -> QuerySet[Product]:
    sold = Coalesce(units_sold_subquery(90), Value(0), output_field=IntegerField())
    qs = (
        annotate_product_stock(with_card_related(_listed(hidden)))
        .annotate(sold_90d=sold, out_last=_out_last())
        .order_by("out_last", "-is_bestseller_pin", "-sold_90d", "-created_at", "-id")
    )
    return qs[:BEST_COUNT]


def _budgets(hidden: frozenset[int]) -> list[Budget]:
    counts = price_bucket_counts(_listed(hidden))
    return [
        Budget(slug, low, high, counts[slug])
        for slug, (low, high) in PRICE_BUCKETS.items()
        if counts[slug]
    ]


def home_sections(lang: str, offers: tuple[ActiveOffer, ...] | None = None) -> HomeSections:
    """`offers` = the request's active offers (the shell's cached property); None reads them.
    The hero, "Novità" and "I più amati" grids share ONE `offer_prices` call."""
    hidden = hidden_product_ids()
    categories = public_terms("category")
    occasions = [o for o in public_terms("occasion") if o.count][:OCCASION_TILES]
    now = timezone.now()
    found = active_offers(now) if offers is None else offers
    plan = hero_plan(found[0], now) if found else None
    tabs, active, new_qs = _new_parts("", categories, hidden)
    grids = [load_products(new_qs), load_products(_best_qs(hidden))]
    if plan is not None:
        grids.append(load_products(plan.qs))
    built = build_cards(grids, lang=lang)
    hero = hero_finish(plan, built[2], lang) if plan is not None else None
    if hero is None:
        hero = hero_offer(lang, now, found) if not found else None  # the dev demo only
    return HomeSections(
        categories=categories,
        new=NewBlock(tabs=tabs, active=active, cards=built[0]),
        best_cards=built[1],
        occasions=occasions,
        offer=hero,
        recipients=[r for r in public_terms("recipient") if r.count],
        budgets=_budgets(hidden),
    )


def home_banners(lang: str, sections: HomeSections, now: datetime | None = None) -> HomeBanners:
    """Hero and promos: the live banners, else the built-in ones (1 query). The category slugs
    come from `sections` (all active categories)."""
    box = sections.gift_box
    return home_views(
        lang,
        live_banners(now or timezone.now()),
        box.slug if box else "",
        {c.slug for c in sections.categories},
    )
