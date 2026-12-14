"""Data for the home page (F1). Fixed query count, no per-card queries.

New arrivals: `is_new` first, then newest. "I più amati": pins, then units sold in the last 90 days,
then newest (so a shop with no sales yet still fills the row). Sold-out products go last there.
"""

from dataclasses import dataclass

from django.db.models import Case, IntegerField, QuerySet, Value, When
from django.db.models.functions import Coalesce

from apps.catalogue.models import Product
from apps.catalogue.public_selectors import (
    Term,
    new_q,
    public_products,
    public_terms,
    with_card_related,
)
from apps.orders.public_selectors import units_sold_subquery
from apps.stock.selectors.stock import annotate_product_stock

from .cards import ShopCard, shop_cards
from .offer import HeroOffer, hero_offer

NEW_COUNT = 12
BEST_COUNT = 12
OCCASION_TILES = 6
NEW_TABS = 4
GIFT_BOX_SLUG = "box-regalo"


@dataclass(frozen=True)
class NewBlock:
    """The "Novità" block: tab chips, the active tab ("" = all) and its cards."""

    tabs: list[Term]
    active: str
    cards: list[ShopCard]


@dataclass(frozen=True)
class HomeSections:
    categories: list[Term]
    new: NewBlock
    best_cards: list[ShopCard]
    occasions: list[Term]
    offer: HeroOffer | None = None

    @property
    def gift_box(self) -> Term | None:
        """The "box-regalo" category when it exists and has public products."""
        return next((c for c in self.categories if c.slug == GIFT_BOX_SLUG and c.count), None)

    @property
    def empty(self) -> bool:
        """No public product at all: the page shows "the shop opens soon"."""
        return (
            not self.new.cards and not self.best_cards and not any(c.count for c in self.categories)
        )


def _new_qs(cat_slug: str) -> QuerySet[Product]:
    qs = public_products().filter(new_q())
    if cat_slug:
        qs = qs.filter(category__slug=cat_slug)
    return annotate_product_stock(with_card_related(qs)).order_by("-is_new", "-created_at", "-id")


def new_block(lang: str, cat_slug: str = "", categories: list[Term] | None = None) -> NewBlock:
    """Tabs = "all" plus the first NEW_TABS categories (by sort) that have new products. A slug that
    is not one of the tabs falls back to "all"."""
    categories = public_terms("category") if categories is None else categories
    with_new = set(public_products().filter(new_q()).values_list("category_id", flat=True))
    tabs = [c for c in categories if c.id in with_new][:NEW_TABS]
    active = cat_slug if any(t.slug == cat_slug for t in tabs) else ""
    cards = shop_cards(_new_qs(active)[:NEW_COUNT], lang=lang)
    return NewBlock(tabs=tabs, active=active, cards=cards)


def _best_cards(lang: str) -> list[ShopCard]:
    sold = Coalesce(units_sold_subquery(90), Value(0), output_field=IntegerField())
    out_last = Case(When(stock_available__lte=0, then=1), default=0, output_field=IntegerField())
    qs = (
        annotate_product_stock(with_card_related(public_products()))
        .annotate(sold_90d=sold, out_last=out_last)
        .order_by("out_last", "-is_bestseller_pin", "-sold_90d", "-created_at", "-id")
    )
    return shop_cards(qs[:BEST_COUNT], lang=lang)


def home_sections(lang: str) -> HomeSections:
    categories = public_terms("category")
    occasions = [o for o in public_terms("occasion") if o.count][:OCCASION_TILES]
    return HomeSections(
        categories=categories,
        new=new_block(lang, "", categories),
        best_cards=_best_cards(lang),
        occasions=occasions,
        offer=hero_offer(lang),
    )
