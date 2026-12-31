"""Product page data (plan-003 F4, F5, Approach 8/9/10). Read-only, fixed query count.

Everything the template needs is computed here: money strings, stock wording, the default and
chosen variant, chip targets and the JSON for product.js. Nothing in the DTOs carries a SKU, a
cost or a stock threshold; the exact stock number appears only inside the `low` label (S5).
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.db.models import (
    Case,
    DecimalField,
    Exists,
    IntegerField,
    Max,
    OuterRef,
    Subquery,
    When,
)
from django.urls import reverse
from django.utils.translation import gettext, ngettext, override

from apps.catalogue.models import Product, ProductImage, Variant
from apps.catalogue.public_selectors import price_from_subquery, public_products
from apps.catalogue.selectors import card_from_values
from apps.core.templatetags.shop_format import money
from apps.marketing.offer_selectors import hidden_product_ids, offer_prices
from apps.shop.models import ShippingMethod
from apps.shop.selectors import shipping_methods
from apps.stock.selectors.stock import (
    PublicStock,
    annotate_product_stock,
    public_variant_stock,
)
from apps.storefront.selectors.cards import ShopCard, card_offers

__all__ = [
    "ChipView",
    "ImageView",
    "OptionView",
    "ProductPage",
    "ShippingRow",
    "VariantView",
    "product_page",
    "related_products",
]


@dataclass(frozen=True)
class VariantView:
    id: int
    v1_id: int | None
    v2_id: int | None
    price_text: str
    compare_text: str  # "" when not on sale
    sale_pct: int | None
    state: str  # ok | low | out
    state_label: str
    image_index: int | None
    sold_out: bool
    on_offer: bool = False  # price_text / compare_text / sale_pct then carry the offer
    offer_note: str = ""  # "Only 3 at this price" when 5 or fewer are left


@dataclass(frozen=True)
class ImageView:
    thumb_url: str
    image_url: str
    width: int
    alt: str


@dataclass(frozen=True)
class ChipView:
    value_id: int
    label: str
    target_id: int  # variant a click on this chip selects
    selected: bool
    sold_out: bool  # every live variant with this value is out of stock


@dataclass(frozen=True)
class OptionView:
    position: int  # 1 or 2
    name: str
    chips: list[ChipView]


@dataclass(frozen=True)
class ShippingRow:
    name: str
    fee_text: str


@dataclass(frozen=True)
class ProductPage:
    product: Product
    product_id: int
    slug: str
    name: str
    short: str
    description: str
    origin: str
    category: str
    category_slug: str
    images: list[ImageView]
    options: list[OptionView]
    variants: list[VariantView]
    selected: VariantView
    main_index: int
    explicit: bool  # the visitor picked a variant (valid ?v=)
    show_from: bool  # prices differ and nothing was picked yet: show "from"
    price_from_text: str
    price_low: Decimal  # what a customer pays now, offers included
    price_high: Decimal
    chip_targets: dict[tuple[int, int], int]
    related: list[ShopCard]
    sold_out: bool
    alternate_paths: dict[str, str]
    contents: list[str]
    variants_json: list[dict[str, Any]]
    shipping: list[ShippingRow]


def _pick(obj: Any, field: str, lang: str) -> str:
    """`<field>_<lang>` falling back to Italian when empty."""
    if lang != "it":
        text = getattr(obj, f"{field}_{lang}", "")
        if text:
            return str(text)
    return str(getattr(obj, f"{field}_it", "") or "")


def _state_label(stock: PublicStock) -> str:
    if stock.state == "out":
        return gettext("Sold out")
    if stock.state == "low" and stock.available_hint:
        return ngettext("Only %(n)d left", "Only %(n)d left", stock.available_hint) % {
            "n": stock.available_hint
        }
    return gettext("In stock")


OFFER_NOTE_AT = 5  # "Only N at this price" from this many units left down


def _offer_note(left: int) -> str:
    if left > OFFER_NOTE_AT:
        return ""
    return ngettext("Only %(n)d at this price", "Only %(n)d at this price", left) % {"n": left}


def _sale_pct(price: Decimal, compare: Decimal | None) -> int | None:
    if compare is None or compare <= price:
        return None
    return round((1 - price / compare) * 100)


def _default_variant(variants: list[Variant], stock: dict[int, PublicStock]) -> Variant:
    """is_default if in stock, else the first in-stock one, else is_default, else the first."""

    def in_stock(v: Variant) -> bool:
        return stock.get(v.pk, PublicStock("out", None)).state != "out"

    flagged = next((v for v in variants if v.is_default), None)
    if flagged is not None and in_stock(flagged):
        return flagged
    first_in_stock = next((v for v in variants if in_stock(v)), None)
    if first_in_stock is not None:
        return first_in_stock
    return flagged or variants[0]


def _chip_target(pool: list[VariantView], selected: VariantView, pos: int) -> int:
    """Chip rule: keep the other option's value if that combination is live; else the first
    in-stock variant with this value; else the first one."""
    other = (lambda v: v.v2_id) if pos == 1 else (lambda v: v.v1_id)
    keep = next((v for v in pool if other(v) == other(selected)), None)
    if keep is not None:
        return keep.id
    in_stock = next((v for v in pool if not v.sold_out), None)
    return (in_stock or pool[0]).id


def _option_views(
    product: Product,
    views: list[VariantView],
    selected: VariantView,
    lang: str,
) -> tuple[list[OptionView], dict[tuple[int, int], int]]:
    options: list[OptionView] = []
    targets: dict[tuple[int, int], int] = {}
    for option in product.options.all():
        pos = option.position
        used = {(v.v1_id if pos == 1 else v.v2_id) for v in views} - {None}
        values = [val for val in option.values.all() if val.pk in used]
        if len(values) < 2:
            continue  # a single value is no choice
        chips = []
        for val in values:
            pool = [v for v in views if (v.v1_id if pos == 1 else v.v2_id) == val.pk]
            target = _chip_target(pool, selected, pos)
            targets[(pos, val.pk)] = target
            chips.append(
                ChipView(
                    value_id=val.pk,
                    label=_pick(val, "value", lang),
                    target_id=target,
                    selected=(selected.v1_id if pos == 1 else selected.v2_id) == val.pk,
                    sold_out=all(v.sold_out for v in pool),
                )
            )
        options.append(OptionView(position=pos, name=_pick(option, "name", lang), chips=chips))
    return options, targets


def _shipping_rows(methods: list[ShippingMethod], lang: str) -> list[ShippingRow]:
    rows = []
    for m in methods:
        if not m.active:
            continue
        if m.fee > 0:
            fee = money(m.fee, lang)
        else:
            with override(lang):  # `lang`, not whatever language happens to be active
                fee = gettext("Free")
        rows.append(ShippingRow(name=_pick(m, "name", lang), fee_text=fee))
    return rows


def _alternate_paths(product: Product) -> dict[str, str]:
    paths = {}
    for code, slug in (("it", product.slug_it), ("en", product.slug_en)):
        with override(code):
            paths[code] = reverse("storefront:product", kwargs={"slug": slug})
    return paths


def related_products(product: Product, *, lang: str, limit: int = 6) -> list[ShopCard]:
    """Same category +2, a shared occasion +1, a shared recipient +1; ties by id.

    One query: cards are built from annotated columns (first image, price range, compare-at of
    the cheapest variant, stock) instead of `shop_cards`, which prefetches in three more queries.
    The term overlap is read in SQL, so the product's own prefetches are not needed."""
    occ_through = Product.occasions.through.objects
    rec_through = Product.recipients.through.objects
    mine_occ = occ_through.filter(product_id=product.pk).values("occasion_id")
    mine_rec = rec_through.filter(product_id=product.pk).values("recipient_id")
    score = (
        Case(
            When(category_id=product.category_id, then=2),
            default=0,
            output_field=IntegerField(),
        )
        + Case(
            When(
                Exists(occ_through.filter(product_id=OuterRef("pk"), occasion_id__in=mine_occ)),
                then=1,
            ),
            default=0,
            output_field=IntegerField(),
        )
        + Case(
            When(
                Exists(rec_through.filter(product_id=OuterRef("pk"), recipient_id__in=mine_rec)),
                then=1,
            ),
            default=0,
            output_field=IntegerField(),
        )
    )
    first_image = ProductImage.objects.filter(product=OuterRef("pk")).order_by("sort", "id")
    live = Variant.objects.filter(product=OuterRef("pk"), active=True, price__isnull=False)
    price = DecimalField(max_digits=10, decimal_places=2)
    rows = (
        annotate_product_stock(
            public_products().exclude(pk=product.pk).exclude(pk__in=hidden_product_ids())
        )
        .select_related("category")
        .annotate(
            rel_score=score,
            img_name=Subquery(first_image.values("image")[:1]),
            thumb_name=Subquery(first_image.values("thumb")[:1]),
            price_low=price_from_subquery(),
            price_high=Subquery(
                live.order_by().values("product").annotate(m=Max("price")).values("m"),
                output_field=price,
            ),
            compare_low=Subquery(
                live.order_by("price", "id").values("compare_at_price")[:1], output_field=price
            ),
        )
        .order_by("-rel_score", "id")[:limit]
    )
    image_storage = ProductImage._meta.get_field("image").storage
    thumb_storage = ProductImage._meta.get_field("thumb").storage
    cards = []
    shown = list(rows)
    offers = card_offers(  # ONE offer_prices call for the whole row of cards (A10)
        Variant.objects.filter(
            product_id__in=[p.pk for p in shown], active=True, price__isnull=False
        ).values_list("pk", "product_id", "price")
    )
    for p in shown:
        prices = [x for x in (p.price_low, p.price_high) if x is not None]
        card = card_from_values(
            name_it=p.name_it,
            name_en=p.name_en,
            category_it=p.category.name_it,
            category_en=p.category.name_en,
            prices=prices,
            compare_at=p.compare_low,
            is_new=p.is_new,
            is_pin=p.is_bestseller_pin,
            created_at=p.created_at,
            image_url=image_storage.url(p.img_name) if p.img_name else "",
            thumb_url=thumb_storage.url(p.thumb_name) if p.thumb_name else "",
            active=p.active,
            slug=p.slug_en if lang == "en" else p.slug_it,
            product_id=p.pk,
            lang=lang,
        )
        cards.append(
            ShopCard(
                card=card,
                product_id=p.pk,
                slug=card.slug,
                sold_out=int(getattr(p, "stock_available", 0) or 0) <= 0,
                offer=offers.get(p.pk),
            )
        )
    return cards


def product_page(product: Product, *, lang: str, variant_id: int | None) -> ProductPage:
    """The page DTO for a product from `find_public_product` (live variants only)."""
    variants = list(product.variants.all())
    stock = public_variant_stock(v.pk for v in variants)
    images = [
        ImageView(
            thumb_url=img.thumb.url,
            image_url=img.image.url,
            width=img.width,
            alt=_pick(img, "alt", lang) or _pick(product, "name", lang),
        )
        for img in product.images.all()
    ]
    image_pos = {img.pk: i for i, img in enumerate(product.images.all())}
    name = _pick(product, "name", lang)

    on_offer = offer_prices(v.pk for v in variants)  # one query; a sold-out variant is absent
    views: list[VariantView] = []
    effective: list[Decimal] = []
    with override(lang):
        for v in variants:
            st = stock.get(v.pk, PublicStock("out", None))
            price = v.price or Decimal(0)
            offer = on_offer.get(v.pk) if st.state != "out" else None
            if offer is not None:
                effective.append(offer.price)
                price_text = money(offer.price, lang)
                compare_text = money(offer.list_price, lang)
                sale_pct: int | None = offer.pct
                note = _offer_note(offer.left)
            else:
                effective.append(price)
                price_text = money(price, lang)
                compare_text = (
                    money(v.compare_at_price, lang)
                    if v.compare_at_price is not None and v.compare_at_price > price
                    else ""
                )
                sale_pct = _sale_pct(price, v.compare_at_price)
                note = ""
            views.append(
                VariantView(
                    id=v.pk,
                    v1_id=v.value1_id,
                    v2_id=v.value2_id,
                    price_text=price_text,
                    compare_text=compare_text,
                    sale_pct=sale_pct,
                    state=st.state,
                    state_label=_state_label(st),
                    image_index=image_pos.get(v.image_id) if v.image_id else None,
                    sold_out=st.state == "out",
                    on_offer=offer is not None,
                    offer_note=note,
                )
            )
    by_id = {v.id: v for v in views}
    explicit = variant_id is not None and variant_id in by_id
    chosen_id = (
        variant_id if explicit and variant_id is not None else _default_variant(variants, stock).pk
    )
    selected = by_id[chosen_id]
    options, targets = _option_views(product, views, selected, lang)

    prices_differ = len(set(effective)) > 1
    contents_text = _pick(product, "contents", lang)
    return ProductPage(
        product=product,
        product_id=product.pk,
        slug=product.slug_en if lang == "en" else product.slug_it,
        name=name,
        short=_pick(product, "short", lang),
        description=_pick(product, "description", lang),
        origin=_pick(product, "origin", lang),
        category=_pick(product.category, "name", lang),
        category_slug=product.category.slug,
        images=images,
        options=options,
        variants=views,
        selected=selected,
        main_index=selected.image_index if selected.image_index is not None else 0,
        explicit=explicit,
        show_from=prices_differ and not explicit,
        price_from_text=money(min(effective), lang) if effective else "",
        price_low=min(effective, default=Decimal(0)),
        price_high=max(effective, default=Decimal(0)),
        chip_targets=targets,
        related=related_products(product, lang=lang),
        sold_out=all(v.sold_out for v in views),
        alternate_paths=_alternate_paths(product),
        contents=[line.strip() for line in contents_text.splitlines() if line.strip()],
        variants_json=[
            {
                "id": v.id,
                "v1": v.v1_id,
                "v2": v.v2_id,
                "price": v.price_text,
                "compare": v.compare_text,
                "pct": v.sale_pct,
                "state": v.state,
                "label": v.state_label,
                "image": v.image_index,
                "out": v.sold_out,
                "offer": v.on_offer,
                "note": v.offer_note,
            }
            for v in views
        ],
        shipping=_shipping_rows(shipping_methods(), lang),
    )
