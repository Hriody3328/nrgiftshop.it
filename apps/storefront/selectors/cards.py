"""Product cards for the shop grid: the shared `ProductCard` plus what the storefront adds."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.db.models import Prefetch, QuerySet, prefetch_related_objects

from apps.catalogue.models import Product, ProductImage, Variant
from apps.catalogue.selectors import ProductCard, product_cards
from apps.marketing.offer_selectors import offer_prices
from apps.stock.selectors.stock import annotate_product_stock


@dataclass(frozen=True)
class CardOffer:
    """The offer price a card shows (A10): the lowest effective price of the product, the normal
    price it is struck from and the percentage of that variant."""

    variant_id: int
    price: Decimal
    list_price: Decimal
    pct: int
    ends_at: datetime
    title_it: str
    title_en: str
    varies: bool = False  # the product's buyable variants differ in EFFECTIVE price: show "from"

    def title(self, lang: str) -> str:
        return self.title_en if lang == "en" else self.title_it


@dataclass(frozen=True)
class ShopCard:
    card: ProductCard
    product_id: int
    slug: str  # the slug of the current language, for the product URL
    sold_out: bool
    single_variant_id: int | None = None  # the one buyable variant, for the card's Add button
    offer: CardOffer | None = None  # set while the cheapest variant is on offer
    hover_image: str = ""  # the thumb of the second photo, shown while the mouse is on the card


@dataclass(frozen=True)
class LoadedProducts:
    """Products of one grid with their related rows prefetched and their stock read, not yet
    turned into cards (so several grids can share ONE `offer_prices` call)."""

    products: list[Product]
    available: dict[int, int]


def load_products(qs: QuerySet[Product]) -> LoadedProducts:
    products = list(qs)
    if not products:
        return LoadedProducts([], {})
    prefetch_related_objects(
        products,
        "category",
        Prefetch("images", queryset=ProductImage.objects.order_by("sort", "id")),
        Prefetch("variants", queryset=Variant.objects.filter(active=True, price__isnull=False)),
    )
    loaded = {p.pk: getattr(p, "stock_available", None) for p in products}
    if any(n is None for n in loaded.values()):
        rows = annotate_product_stock(Product.objects.filter(pk__in=list(loaded)))
        loaded = {r.pk: getattr(r, "stock_available", 0) for r in rows}
    return LoadedProducts(products, {pk: int(n or 0) for pk, n in loaded.items()})


def build_cards(grids: Iterable[LoadedProducts], *, lang: str) -> list[list[ShopCard]]:
    """One list of cards per grid, in the order of each grid's products; the offer prices of all
    grids come from a single `offer_prices` call."""
    grids = list(grids)
    offers = card_offers(
        (v.pk, p.pk, v.price)
        for g in grids
        for p in g.products
        for v in p.variants.all()
        if v.price is not None
    )
    out: list[list[ShopCard]] = []
    for g in grids:
        if not g.products:
            out.append([])
            continue
        cards = product_cards(g.products, lang=lang)
        out.append(
            [
                ShopCard(
                    card=c,
                    product_id=p.pk,
                    slug=c.slug,
                    sold_out=g.available.get(p.pk, 0) <= 0,
                    single_variant_id=_single_buyable(p, g.available.get(p.pk, 0)),
                    offer=offers.get(p.pk),
                    hover_image=second_thumb(p),
                )
                for p, c in zip(g.products, cards, strict=True)
            ]
        )
    return out


def second_thumb(product: Product) -> str:
    """The thumb of the second photo ("" without one). Reads the prefetched images."""
    images = list(product.images.all())
    return images[1].thumb.url if len(images) > 1 and images[1].thumb else ""


def shop_cards(qs: QuerySet[Product], *, lang: str) -> list[ShopCard]:
    """Cards in the order of `qs` (which may be sliced). Related rows are prefetched on the loaded
    products and stock is read in one extra query when `qs` is not annotated with
    `stock_available` (see `stock.annotate_product_stock`). A product is sold out when its
    available stock is 0 or less."""
    return build_cards([load_products(qs)], lang=lang)[0]


def _single_buyable(product: Product, available: int) -> int | None:
    """The id of the product's only active priced variant when it is in stock, else None (a
    product with a choice to make needs its product page)."""
    variants = list(product.variants.all())  # the prefetch above: active and priced only
    if len(variants) != 1 or available <= 0:
        return None
    return variants[0].pk


def card_offers(variants: Iterable[tuple[int, int, Decimal | None]]) -> dict[int, CardOffer]:
    """product id -> its card offer, from (variant id, product id, normal price) rows, with ONE
    `offer_prices` call for the whole page (OF25, A10). A product shows an offer only when its
    cheapest effective price is an offered variant (ties go to the offered one); price buckets
    and sorting keep using the normal price."""
    rows = list(variants)
    found = offer_prices(vid for vid, _, _ in rows)
    if not found:
        return {}
    best: dict[int, tuple[Decimal, int, int]] = {}  # product -> (effective, offered?, variant)
    effective: dict[int, set[Decimal]] = {}
    for variant_id, product_id, price in rows:
        if price is None:
            continue
        offered = found.get(variant_id)
        key = (offered.price if offered else price, 0 if offered else 1, variant_id)
        effective.setdefault(product_id, set()).add(key[0])
        if product_id not in best or key < best[product_id]:
            best[product_id] = key
    out: dict[int, CardOffer] = {}
    for product_id, (_, not_offered, variant_id) in best.items():
        if not_offered:
            continue
        o = found[variant_id]
        out[product_id] = CardOffer(
            variant_id,
            o.price,
            o.list_price,
            o.pct,
            o.ends_at,
            o.title_it,
            o.title_en,
            len(effective[product_id]) > 1,
        )
    return out
