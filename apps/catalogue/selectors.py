"""Read-only catalogue queries. Constant query counts however many products there are (Q4)."""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import (
    Count,
    Exists,
    Max,
    Min,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Value,
)
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.audit.selectors import for_object

from .models import (
    Category,
    Occasion,
    Product,
    ProductImage,
    ProductOption,
    Recipient,
    Variant,
)

NEW_DAYS = 30
SORTS = {
    # name_sort: the English name, else the Italian one (the portal shows English, D0012)
    "name": ("name_sort", "id"),
    "-name": ("-name_sort", "-id"),
    "price": ("price_min", "name_sort", "id"),
    "-price": ("-price_min", "name_sort", "id"),
    "-created": ("-created_at", "-id"),
}
STATUSES = ("active", "inactive", "no_price", "demo")
TAGS = ("new", "pin")
_TERMS: dict[str, Any] = {"category": Category, "occasion": Occasion, "recipient": Recipient}


@dataclass(frozen=True)
class ProductCard:
    """Everything the shop card shows (shared by the portal Site view and plan-003)."""

    product_id: int | None
    slug: str
    name: str
    category: str
    image_url: str
    thumb_url: str
    price_from: Decimal | None
    price_varies: bool
    compare_at: Decimal | None
    sale_pct: int | None
    badge: str | None  # "sale" > "new" > "top"
    active: bool


# --- cards --------------------------------------------------------------


def card_from_values(
    *,
    name_it: str,
    name_en: str = "",
    category_it: str = "",
    category_en: str = "",
    prices: Sequence[Decimal] = (),
    compare_at: Decimal | None = None,
    is_new: bool = False,
    is_pin: bool = False,
    created_at: datetime | None = None,
    image_url: str = "",
    thumb_url: str = "",
    active: bool = True,
    slug: str = "",
    product_id: int | None = None,
    lang: str = "it",
) -> ProductCard:
    """Build a card from plain values (also used by the live preview from unsaved data).

    `prices` are the prices of the sellable variants; `compare_at` belongs to the lowest one.
    """
    english = lang == "en"
    low = min(prices) if prices else None
    on_sale = bool(low is not None and compare_at is not None and compare_at > low)
    sale_pct = None
    if on_sale and low is not None and compare_at is not None:
        sale_pct = round((1 - low / compare_at) * 100)
    recent = created_at is not None and created_at >= timezone.now() - timedelta(days=NEW_DAYS)
    badge = "sale" if on_sale else "new" if (is_new or recent) else "top" if is_pin else None
    return ProductCard(
        product_id=product_id,
        slug=slug,
        name=(name_en if english else "") or name_it,
        category=(category_en if english else "") or category_it,
        image_url=image_url,
        thumb_url=thumb_url,
        price_from=low,
        price_varies=len(set(prices)) > 1,
        compare_at=compare_at if on_sale else None,
        sale_pct=sale_pct,
        badge=badge,
        active=active,
    )


def _sellable(product: Product) -> list[Variant]:
    """Active priced variants, else any priced ones (an inactive product still shows a price)."""
    all_variants = list(product.variants.all())  # uses the prefetch
    live = [v for v in all_variants if v.active and v.price is not None]
    return live or [v for v in all_variants if v.price is not None]


def product_cards(products: Iterable[Product], *, lang: str = "it") -> list[ProductCard]:
    """Cards for products loaded by `product_list` / `product_detail` (prefetched)."""
    cards = []
    for p in products:
        sellable = _sellable(p)
        low = min(sellable, key=lambda v: v.price or Decimal(0), default=None)
        images = list(p.images.all())
        first = images[0] if images else None
        cards.append(
            card_from_values(
                name_it=p.name_it,
                name_en=p.name_en,
                category_it=p.category.name_it,
                category_en=p.category.name_en,
                prices=[v.price for v in sellable if v.price is not None],
                compare_at=low.compare_at_price if low else None,
                is_new=p.is_new,
                is_pin=p.is_bestseller_pin,
                created_at=p.created_at,
                image_url=first.image.url if first else "",
                thumb_url=first.thumb.url if first else "",
                active=p.active,
                slug=p.slug_en if lang == "en" else p.slug_it,
                product_id=p.pk,
                lang=lang,
            )
        )
    return cards


def single_variant(product: Product) -> Variant | None:
    """The only variant of a product without options (its price, SKU and weight are edited on
    the product form), else None. Reads the prefetch of `product_detail`."""
    variants = list(product.variants.all())
    if len(variants) == 1 and not list(product.options.all()):
        return variants[0]
    return None


def missing_variant_count(product: Product) -> int:
    """How many option-value combinations have no variant yet (what "Generate missing variants"
    would create). Reads the prefetch of `product_detail`."""
    options = list(product.options.all())
    if not options:
        return 0
    have = {(v.value1_id, v.value2_id) for v in product.variants.all()}
    first = [v.pk for v in options[0].values.all()]
    second: list[int | None] = [None]
    if len(options) > 1:
        second = [v.pk for v in options[1].values.all()]
    return sum(1 for a in first for b in second if (a, b) not in have)


def current_single_variant(product_id: int) -> Variant | None:
    """Same rule as `single_variant`, read fresh from the database (for use under a lock)."""
    if ProductOption.objects.filter(product_id=product_id).exists():
        return None
    found = list(Variant.objects.filter(product_id=product_id)[:2])
    return found[0] if len(found) == 1 else None


def preview_card(
    product: Product | None,
    *,
    name_it: str,
    name_en: str,
    category: Category | None,
    is_new: bool,
    is_pin: bool,
    form_prices: tuple[Decimal | None, Decimal | None] | None,
    placeholder: str = "",
) -> ProductCard:
    """The shop card for the live preview: saved data of `product` (if any) overlaid with the
    unsaved form values. `form_prices` = (price, compare_at) replaces the saved price when the
    product has a single variant (or is new) and the form had price fields; None keeps it."""
    base = product_cards([product])[0] if product is not None else None
    prices: list[Decimal] = []
    compare_at: Decimal | None = None
    if product is not None:
        saved = [v for v in product.variants.all() if v.price is not None]
        live = [v for v in saved if v.active] or saved
        prices = [v.price for v in live if v.price is not None]
        low = min(live, key=lambda v: v.price or Decimal(0), default=None)
        compare_at = low.compare_at_price if low else None
    if form_prices is not None and (product is None or single_variant(product) is not None):
        price, compare_at = form_prices
        prices = [price] if price is not None else []
    category = category or (product.category if product else None)
    return card_from_values(
        name_it=name_it or (product.name_it if product else "") or placeholder,
        name_en=name_en,
        category_it=category.name_it if category else "",
        category_en=category.name_en if category else "",
        prices=prices,
        compare_at=compare_at,
        is_new=is_new,
        is_pin=is_pin,
        created_at=product.created_at if product else None,
        image_url=base.image_url if base else "",
        thumb_url=base.thumb_url if base else "",
        active=True,
    )


# --- product list / detail ---------------------------------------------


def _with_related(qs: QuerySet[Product]) -> QuerySet[Product]:
    return qs.select_related("category").prefetch_related(
        Prefetch("images", queryset=ProductImage.objects.order_by("sort", "id")),
        Prefetch("variants", queryset=Variant.objects.order_by("id")),
    )


# the status filters that are a plain column test; "no_price" needs the `needs_price` annotation
_STATUS_Q = {"active": Q(active=True), "inactive": Q(active=False), "demo": Q(is_demo=True)}


def _unpriced() -> QuerySet[Variant]:
    return Variant.objects.filter(product=OuterRef("pk"), price__isnull=True)


def _filtered(*, q: str, category: int | None, status: str, tag: str) -> QuerySet[Product]:
    qs = Product.objects.all()
    q = q.strip()
    if q:
        by_sku = Variant.objects.filter(product=OuterRef("pk"), sku__icontains=q)
        qs = qs.filter(Q(name_it__icontains=q) | Q(name_en__icontains=q) | Exists(by_sku))
    if category:
        qs = qs.filter(category_id=category)
    if status in _STATUS_Q:
        qs = qs.filter(_STATUS_Q[status])
    if tag == "new":
        qs = qs.filter(is_new=True)
    elif tag == "pin":
        qs = qs.filter(is_bestseller_pin=True)
    return qs


def product_list(
    *,
    q: str = "",
    category: int | None = None,
    status: str = "",
    tag: str = "",
    sort: str = "name",
) -> QuerySet[Product]:
    """Products with `price_min`, `price_max`, `variant_count`, `needs_price` annotated.

    Prices cover active variants (any priced one when none is active). Images and variants
    are prefetched, so a page costs a fixed number of queries.
    """
    qs = _filtered(q=q, category=category, status=status, tag=tag).annotate(
        price_min=Coalesce(
            Min("variants__price", filter=Q(variants__active=True)), Min("variants__price")
        ),
        price_max=Coalesce(
            Max("variants__price", filter=Q(variants__active=True)), Max("variants__price")
        ),
        variant_count=Count("variants"),
        needs_price=Exists(_unpriced()),
        name_sort=Coalesce(NullIf("name_en", Value("")), "name_it"),
    )
    if status == "no_price":
        qs = qs.filter(needs_price=True)
    return _with_related(qs).order_by(*SORTS.get(sort, SORTS["name"]))


def product_status_counts(
    *, q: str = "", category: int | None = None, tag: str = ""
) -> dict[str, int]:
    """How many products each status filter of `product_list` gives for this search, category
    and tag: `all`, `active`, `inactive`, `no_price`, `demo`. One query, no money."""
    tests = {**_STATUS_Q, "no_price": Q(needs_price=True)}
    totals = (
        _filtered(q=q, category=category, status="", tag=tag)
        .annotate(needs_price=Exists(_unpriced()))
        # `n_` aliases: a plain "active" would shadow the model field the filters test
        .aggregate(
            n_all=Count("pk"),
            **{f"n_{key}": Count("pk", filter=test) for key, test in tests.items()},
        )
    )
    return {key.removeprefix("n_"): value for key, value in totals.items()}


def product_detail(product_id: int) -> Product | None:
    """The edit page: category, images, options with values, variants, occasions, recipients."""
    qs = (
        Product.objects.select_related("category")
        .prefetch_related(
            "occasions",
            "recipients",
            Prefetch("images", queryset=ProductImage.objects.order_by("sort", "id")),
            Prefetch(
                "variants",
                queryset=Variant.objects.select_related("value1", "value2", "image").order_by("id"),
            ),
            "options__values",
        )
        .filter(pk=product_id)
    )
    return qs.first()


# --- taxonomy -----------------------------------------------------------


def term_list(kind: str) -> QuerySet[Any]:
    """Category / occasion / recipient rows in order, each with `product_count`."""
    try:
        model = _TERMS[kind]
    except KeyError:
        raise ValueError(f"Unknown taxonomy kind: {kind}") from None
    return model.objects.annotate(product_count=Count("products")).order_by("sort", "id")


def term_counts() -> dict[str, int]:
    """How many categories, occasions and recipients there are (the tabs of the categories page)."""
    return {kind: model.objects.count() for kind, model in _TERMS.items()}


# --- export / checks / history -----------------------------------------

EXPORT_HEADER = [
    "SKU",
    "Product",
    "Category",
    "Option 1",
    "Option 2",
    "Price",
    "Compare at",
    "Weight g",
    "Default",
    "Variant active",
    "Product active",
]


def _options_text(value: Any) -> str:
    return f"{value.option.name_it}: {value.value_it}" if value else ""


def export_rows(
    *,
    q: str = "",
    category: int | None = None,
    status: str = "",
    tag: str = "",
    ids: Sequence[int] | None = None,
) -> Iterator[list[Any]]:
    """One row per variant of the filtered (or selected) products. Raw values; the
    workbook writer types them (money stays a number) and keeps text from being a formula."""
    products = _filtered(q=q, category=category, status=status, tag=tag)
    if ids is not None:
        products = products.filter(pk__in=ids)
    if status == "no_price":
        products = products.filter(variants__price__isnull=True).distinct()
    variants = (
        Variant.objects.filter(product__in=products.values("pk"))
        .select_related("product__category", "value1__option", "value2__option")
        .order_by("product__name_it", "product_id", "id")
    )
    for v in variants.iterator():
        yield [
            v.sku,
            v.product.name_it,
            v.product.category.name_it,
            _options_text(v.value1),
            _options_text(v.value2),
            v.price,
            v.compare_at_price,
            v.weight_g,
            v.is_default,
            v.active,
            v.product.active,
        ]


def products_with_bad_default() -> QuerySet[Product]:
    """Products that do not have exactly one default variant (should always be empty)."""
    return Product.objects.annotate(
        defaults=Count("variants", filter=Q(variants__is_default=True))
    ).exclude(defaults=1)


def product_name(product_id: int) -> str | None:
    """The English name, else the Italian one; None when there is no such product."""
    names = Product.objects.filter(pk=product_id).values_list("name_en", "name_it").first()
    return (names[0] or names[1]) if names else None


# kind -> the start of its log actions; options and their values count as variants
HISTORY_KINDS: dict[str, tuple[str, ...]] = {
    "price": ("price_",),
    "product": ("product_",),
    "variant": ("variant_", "option_", "value_"),
    "photo": ("image_",),
}


def product_history(product_id: int, kind: str = "") -> QuerySet[ActivityLog]:
    """The product's log, newest first; `kind` (a key of HISTORY_KINDS) keeps one sort of change."""
    rows = for_object("catalogue.product", product_id).select_related("actor")
    wanted = Q()
    for start in HISTORY_KINDS.get(kind, ()):
        wanted |= Q(action__startswith=f"catalogue.{start}")
    return rows.filter(wanted)
