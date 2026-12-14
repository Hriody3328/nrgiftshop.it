"""Read-only queries for the public storefront (plan-003). Constant query counts.

One visibility rule (F12, S5): a product is public when it is active, its category is active and
it has at least one active variant with a price. Inactive or unpriced variants are never loaded.
No cost, threshold or stock number is selected here.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.db.models import (
    Count,
    DecimalField,
    Exists,
    Min,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Subquery,
)
from django.utils import timezone

from .models import (
    Category,
    Occasion,
    Product,
    ProductImage,
    ProductOption,
    Recipient,
    Variant,
)
from .selectors import NEW_DAYS

__all__ = [
    "NEW_DAYS",
    "NavTerms",
    "Term",
    "find_public_product",
    "nav_terms",
    "new_q",
    "price_from_subquery",
    "public_products",
    "public_terms",
    "with_card_related",
]

_TERMS: dict[str, Any] = {"category": Category, "occasion": Occasion, "recipient": Recipient}


@dataclass(frozen=True)
class Term:
    """A category / occasion / recipient with the number of public products in it."""

    id: int
    slug: str
    name_it: str
    name_en: str
    image_url: str
    count: int


@dataclass(frozen=True)
class NavTerms:
    categories: list[Term]
    occasions: list[Term]


def _live_variants() -> QuerySet[Variant]:
    """Variants a customer may see: active and priced."""
    return Variant.objects.filter(active=True, price__isnull=False)


def public_products() -> QuerySet[Product]:
    """Active products of an active category with at least one active priced variant."""
    live = _live_variants().filter(product=OuterRef("pk"))
    return Product.objects.filter(active=True, category__active=True).filter(Exists(live))


def new_q(now: datetime | None = None) -> Q:
    """`is_new` flag or created within the last NEW_DAYS days."""
    now = now or timezone.now()
    return Q(is_new=True) | Q(created_at__gte=now - timedelta(days=NEW_DAYS))


def price_from_subquery() -> Subquery:
    """Lowest price of the active priced variants of the outer product."""
    lowest = (
        _live_variants()
        .filter(product=OuterRef("pk"))
        .order_by()
        .values("product")
        .annotate(low=Min("price"))
        .values("low")
    )
    return Subquery(lowest, output_field=DecimalField(max_digits=10, decimal_places=2))


def _images() -> QuerySet[ProductImage]:
    return ProductImage.objects.order_by("sort", "id")


def with_card_related(qs: QuerySet[Product]) -> QuerySet[Product]:
    """Category, images and the live variants, so cards cost a fixed number of queries."""
    return qs.select_related("category").prefetch_related(
        Prefetch("images", queryset=_images()),
        Prefetch("variants", queryset=_live_variants().order_by("id")),
    )


def find_public_product(slug: str, lang: str) -> tuple[Product | None, str | None]:
    """The public product for `slug` in `lang`, with what the product page reads per row.

    Returns (product, None) for a slug of the right language, (product, canonical_slug) when the
    slug belongs to the other language (the caller answers 301), (None, None) otherwise."""
    own, other = ("slug_en", "slug_it") if lang == "en" else ("slug_it", "slug_en")
    qs = (
        public_products()
        .filter(Q(**{own: slug}) | Q(**{other: slug}))
        .select_related("category")
        .prefetch_related(
            # occasions / recipients are not prefetched: the product page reads them in SQL
            # (related products), so a prefetch would only add 2 queries
            Prefetch("images", queryset=_images()),
            Prefetch(
                "variants",
                queryset=_live_variants()
                .select_related("value1", "value2", "image")
                .order_by("id"),
            ),
            Prefetch(
                "options",
                queryset=ProductOption.objects.prefetch_related("values").order_by("position"),
            ),
        )
    )
    found = list(qs[:2])  # slugs are unique per column, so two rows = one per column
    if not found:
        return None, None
    product = next((p for p in found if getattr(p, own) == slug), found[0])
    if getattr(product, own) == slug:
        return product, None
    return product, getattr(product, own)


def _term_image(kind: str, row: Any) -> str:
    image = getattr(row, "image", None)  # recipients have none
    if image:
        return str(image.url)
    thumb = getattr(row, "fallback_thumb", "")
    if kind == "category" and thumb:
        return str(ProductImage._meta.get_field("thumb").storage.url(thumb))
    return ""


def public_terms(kind: str) -> list[Term]:
    """Terms in order, each with its public product count (one query). Categories: active ones
    only, with the first public product thumb as image fallback."""
    try:
        model = _TERMS[kind]
    except KeyError:
        raise ValueError(f"Unknown taxonomy kind: {kind}") from None
    counted = Count(
        "products", filter=Q(products__in=public_products().values("pk")), distinct=True
    )
    qs = model.objects.annotate(public_count=counted).order_by("sort", "id")
    if kind == "category":
        first = (
            ProductImage.objects.filter(
                product__category_id=OuterRef("pk"),
                product__in=public_products().values("pk"),
            )
            .order_by("sort", "id")
            .values("thumb")[:1]
        )
        qs = qs.filter(active=True).annotate(fallback_thumb=Subquery(first))
    return [
        Term(
            id=row.pk,
            slug=row.slug,
            name_it=row.name_it,
            name_en=row.name_en,
            image_url=_term_image(kind, row),
            count=row.public_count,
        )
        for row in qs
    ]


def nav_terms() -> NavTerms:
    """Categories and occasions for the header and footer (2 queries)."""
    return NavTerms(categories=public_terms("category"), occasions=public_terms("occasion"))
