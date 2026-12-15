"""Product cards for the shop grid: the shared `ProductCard` plus what the storefront adds."""

from dataclasses import dataclass

from django.db.models import Prefetch, QuerySet, prefetch_related_objects

from apps.catalogue.models import Product, ProductImage, Variant
from apps.catalogue.selectors import ProductCard, product_cards
from apps.stock.selectors.stock import annotate_product_stock


@dataclass(frozen=True)
class ShopCard:
    card: ProductCard
    product_id: int
    slug: str  # the slug of the current language, for the product URL
    sold_out: bool
    single_variant_id: int | None = None  # the one buyable variant, for the card's Add button


def shop_cards(qs: QuerySet[Product], *, lang: str) -> list[ShopCard]:
    """Cards in the order of `qs` (which may be sliced). Related rows are prefetched on the loaded
    products and stock is read in one extra query when `qs` is not annotated with
    `stock_available` (see `stock.annotate_product_stock`). A product is sold out when its
    available stock is 0 or less."""
    products = list(qs)
    if not products:
        return []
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
    available = {pk: int(n or 0) for pk, n in loaded.items()}
    cards = product_cards(products, lang=lang)
    return [
        ShopCard(
            card=c,
            product_id=p.pk,
            slug=c.slug,
            sold_out=available.get(p.pk, 0) <= 0,
            single_variant_id=_single_buyable(p, available.get(p.pk, 0)),
        )
        for p, c in zip(products, cards, strict=True)
    ]


def _single_buyable(product: Product, available: int) -> int | None:
    """The id of the product's only active priced variant when it is in stock, else None (a
    product with a choice to make needs its product page)."""
    variants = list(product.variants.all())  # the prefetch above: active and priced only
    if len(variants) != 1 or available <= 0:
        return None
    return variants[0].pk
