"""plan-003 WP3: product page selector (D1, D2, D3, D4, S5, F4 states)."""

import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.catalogue.models import (
    Category,
    Occasion,
    OptionValue,
    Product,
    ProductImage,
    ProductOption,
    Recipient,
    Variant,
)
from apps.catalogue.public_selectors import find_public_product
from apps.shop.models import ShippingMethod
from apps.stock.services._common import SYSTEM
from apps.stock.services.purchases import LineInput, receive_purchase
from apps.storefront.selectors.product import product_page, related_products

pytestmark = pytest.mark.django_db

_n = iter(range(1, 10_000))


@dataclass
class V:
    """One variant spec: option value labels (or None), price, stock and flags."""

    v1: str | None = None
    v2: str | None = None
    price: str = "10.00"
    compare: str | None = None
    qty: int = 5
    default: bool = False
    active: bool = True
    image: int | None = None  # index into the product images
    threshold: int = 3


@dataclass
class Built:
    product: Product
    variants: dict[tuple[str | None, str | None], Variant] = field(default_factory=dict)


def build_product(
    category: Category,
    slug: str = "rosa",
    *,
    variants: list[V] | None = None,
    options: tuple[tuple[str, ...], ...] = (),
    images: int = 0,
    **fields,
) -> Built:
    """A public product with options, variants, images and stock lots (direct ORM, no services)."""
    fields.setdefault("name_it", slug.title())
    product = Product.objects.create(
        slug_it=slug, slug_en=fields.pop("slug_en", f"{slug}-en"), category=category,
        active=True, **fields,
    )  # fmt: skip
    imgs = [
        ProductImage.objects.create(
            product=product, image=f"p/{slug}-{i}.jpg", thumb=f"p/{slug}-{i}-t.jpg",
            width=1000, height=1250, sort=i,
        )
        for i in range(images)
    ]  # fmt: skip
    values: dict[str, OptionValue] = {}
    for pos, labels in enumerate(options, start=1):
        opt = ProductOption.objects.create(product=product, position=pos, name_it=f"Opt{pos}")
        for sort, label in enumerate(labels):
            values[label] = OptionValue.objects.create(option=opt, value_it=label, sort=sort)
    built = Built(product)
    for spec in variants or [V()]:
        variant = Variant.objects.create(
            product=product,
            sku=f"SKU-{next(_n):04d}",
            value1=values.get(spec.v1 or ""),
            value2=values.get(spec.v2 or ""),
            price=Decimal(spec.price),
            compare_at_price=Decimal(spec.compare) if spec.compare else None,
            is_default=spec.default,
            active=spec.active,
            image=imgs[spec.image] if spec.image is not None else None,
            low_stock_threshold=spec.threshold,
        )
        if spec.qty:
            receive_purchase(
                actor=SYSTEM,
                entry_key=uuid.uuid4(),
                supplier_id=None,
                date=timezone.localdate(),
                lines=[LineInput(variant.pk, spec.qty, Decimal("1.00"))],
            )
        built.variants[(spec.v1, spec.v2)] = variant
    return built


@pytest.fixture
def cat(db):
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


def page_for(built: Built, *, lang="it", v=None, slug=None):
    found, canonical = find_public_product(slug or built.product.slug_it, "it")
    assert found is not None and canonical is None
    return product_page(found, lang=lang, variant_id=v)


# --- default variant ----------------------------------------------------


def test_default_is_the_flagged_variant_when_in_stock(cat):
    b = build_product(cat, options=(("S", "M"),), variants=[V("S"), V("M", default=True)])
    assert page_for(b).selected.id == b.variants[("M", None)].pk


def test_default_skips_a_sold_out_flagged_variant(cat):
    b = build_product(
        cat,
        options=(("S", "M", "L"),),
        variants=[V("S", qty=0), V("M", default=True, qty=0), V("L")],
    )
    assert page_for(b).selected.id == b.variants[("L", None)].pk


def test_default_falls_back_to_flagged_then_first_when_all_out(cat):
    b = build_product(
        cat,
        options=(("S", "M"),),
        variants=[V("S", qty=0), V("M", default=True, qty=0)],
    )
    page = page_for(b)
    assert page.selected.id == b.variants[("M", None)].pk and page.sold_out
    b2 = build_product(cat, "luna", options=(("S", "M"),), variants=[V("S", qty=0), V("M", qty=0)])
    assert page_for(b2, slug="luna").selected.id == b2.variants[("S", None)].pk


# --- ?v= ----------------------------------------------------------------


def test_v_selects_a_live_variant_including_sold_out(cat):
    b = build_product(cat, options=(("S", "M"),), variants=[V("S"), V("M", qty=0)])
    page = page_for(b, v=b.variants[("M", None)].pk)
    assert page.selected.sold_out and page.explicit and not page.show_from


def test_v_of_inactive_or_foreign_variant_is_ignored(cat):
    b = build_product(
        cat, options=(("S", "M"),), variants=[V("S", default=True), V("M", active=False)]
    )
    other = build_product(cat, "altro")
    for bad in (b.variants[("M", None)].pk, other.variants[(None, None)].pk, 999_999):
        page = page_for(b, v=bad)
        assert page.selected.id == b.variants[("S", None)].pk and not page.explicit


# --- chips --------------------------------------------------------------


def test_chip_targets_keep_the_other_value(cat):
    b = build_product(
        cat,
        options=(("S", "M"), ("Red", "Blue")),
        variants=[V("S", "Red", default=True), V("S", "Blue"), V("M", "Red"), V("M", "Blue")],
    )
    page = page_for(b)
    vs = b.variants
    # selected S/Red: clicking M keeps Red; clicking Blue keeps S
    assert [o.position for o in page.options] == [1, 2]
    m = next(c for c in page.options[0].chips if c.label == "M")
    blue = next(c for c in page.options[1].chips if c.label == "Blue")
    assert m.target_id == vs[("M", "Red")].pk and blue.target_id == vs[("S", "Blue")].pk
    assert [c.selected for c in page.options[0].chips] == [True, False]
    assert page.chip_targets[(1, m.value_id)] == vs[("M", "Red")].pk


def test_chip_target_falls_back_to_in_stock_then_first(cat):
    b = build_product(
        cat,
        options=(("S", "M"), ("Red", "Blue")),
        variants=[V("S", "Red", default=True), V("M", "Red", qty=0), V("M", "Blue")],
    )
    page = page_for(b)
    m = next(c for c in page.options[0].chips if c.label == "M")
    # M/Red exists but is sold out: the rule keeps the other value while the combination is live
    assert m.target_id == b.variants[("M", "Red")].pk
    blue = next(c for c in page.options[1].chips if c.label == "Blue")
    # S/Blue does not exist: first in-stock variant with Blue
    assert blue.target_id == b.variants[("M", "Blue")].pk
    sold = page_for(
        build_product(
            cat,
            "mix",
            options=(("S", "M"), ("Red", "Blue")),
            variants=[V("S", "Red", default=True), V("M", "Blue", qty=0)],
        ),
        slug="mix",
    )
    blue2 = next(c for c in sold.options[1].chips if c.label == "Blue")
    assert blue2.sold_out and blue2.target_id


def test_option_with_one_live_value_and_no_options_have_no_pickers(cat):
    b = build_product(cat, options=(("S", "M"),), variants=[V("S"), V("M", active=False)])
    assert page_for(b).options == []
    assert page_for(build_product(cat, "solo"), slug="solo").options == []


# --- images, JSON, stock wording ---------------------------------------


def test_variant_image_follows_the_variant(cat):
    b = build_product(
        cat,
        options=(("S", "M"),),
        images=3,
        variants=[V("S", default=True, image=2), V("M", image=1)],
    )
    page = page_for(b)
    assert page.main_index == 2
    assert page_for(b, v=b.variants[("M", None)].pk).main_index == 1
    assert [v.image_index for v in page.variants] == [2, 1]
    assert len(page.images) == 3 and page.images[0].image_url.endswith("p/rosa-0.jpg")


def test_json_has_no_sku_cost_or_threshold_and_no_stock_number_unless_low(cat):
    b = build_product(
        cat, options=(("S", "M", "L"),),
        variants=[V("S", qty=50), V("M", qty=2), V("L", qty=0)],
    )  # fmt: skip
    page = page_for(b, lang="en")
    blob = json.dumps(page.variants_json)
    for forbidden in ("sku", "SKU-", "cost", "threshold", "available"):
        assert forbidden not in blob
    # The stock number (50) must not show. Row ids are left out of this check: an id such as 250
    # contains "50" once earlier tests have used up the sequence (an order-dependent false alarm).
    ids = ("id", "v1", "v2")
    shown = json.dumps([{k: v for k, v in d.items() if k not in ids} for d in page.variants_json])
    assert "50" not in shown
    by = {v.id: v for v in page.variants}
    s, m, ll = (by[b.variants[(k, None)].pk] for k in ("S", "M", "L"))
    assert (s.state, s.state_label) == ("ok", "In stock")
    assert (m.state, m.state_label) == ("low", "Only 2 left")
    assert (ll.state, ll.state_label, ll.sold_out) == ("out", "Sold out", True)
    assert all(
        set(d)
        == {
            "id",
            "v1",
            "v2",
            "price",
            "compare",
            "pct",
            "state",
            "label",
            "image",
            "out",
            "offer",
            "note",
        }
        for d in page.variants_json
    )


def test_never_stocked_variant_is_sold_out(cat):
    b = build_product(cat, variants=[V(qty=0)])
    assert page_for(b).sold_out


def test_prices_sale_and_from(cat):
    b = build_product(
        cat, options=(("S", "M"),),
        variants=[V("S", price="10.00", compare="20.00", default=True), V("M", price="15.00")],
    )  # fmt: skip
    page = page_for(b)
    assert page.show_from and page.price_from_text == "€10.00"
    sel = page.selected
    assert (sel.price_text, sel.compare_text, sel.sale_pct) == ("€10.00", "€20.00", 50)
    assert page_for(b, v=b.variants[("M", None)].pk).show_from is False
    flat = page_for(build_product(cat, "flat"), slug="flat")
    assert (
        not flat.show_from and flat.selected.compare_text == "" and flat.selected.sale_pct is None
    )


# --- text, paths, shipping ---------------------------------------------


def test_texts_fall_back_to_italian_and_contents_split(cat):
    b = build_product(
        cat, name_en="", short_it="Breve", contents_it="Rose\n\n  Biglietto \n",
        origin_it="Firenze", description_it="D1",
    )  # fmt: skip
    en = page_for(b, lang="en")
    assert (en.name, en.short, en.origin, en.category) == ("Rosa", "Breve", "Firenze", "Flowers")
    assert en.contents == ["Rose", "Biglietto"] and en.slug == "rosa-en"
    assert page_for(b).slug == "rosa" and page_for(b).category == "Fiori"


def test_alternate_paths_use_each_language_slug(cat):
    page = page_for(build_product(cat, slug_en="red-rose"))
    assert page.alternate_paths == {"it": "/it/prodotto/rosa/", "en": "/en/product/red-rose/"}


def test_shipping_rows_show_real_fees_and_skip_inactive(cat, shop_settings):
    ShippingMethod.objects.filter(code="standard").update(
        fee=Decimal("5.90"), name_it="Standard", name_en="Standard"
    )
    ShippingMethod.objects.filter(code="express").update(active=False)
    ShippingMethod.objects.filter(code="pickup").update(fee=Decimal("0"))
    rows = page_for(build_product(cat), lang="en").shipping
    names = {r.name: r.fee_text for r in rows}
    assert names["Standard"] == "€5.90" and "Free" in names.values()
    assert all("xpress" not in r.name for r in rows)


# --- related ------------------------------------------------------------


def test_related_order_category_beats_one_shared_occasion(cat):
    other_cat = Category.objects.create(slug="dolci", name_it="Dolci", name_en="Sweets")
    occ = Occasion.objects.create(slug="natale", name_it="Natale")
    rec = Recipient.objects.create(slug="lei", name_it="Lei")
    main = build_product(cat, "main")
    main.product.occasions.add(occ)
    main.product.recipients.add(rec)
    same_cat = build_product(cat, "same-cat")
    occ_only = build_product(other_cat, "occ-only")
    occ_only.product.occasions.add(occ)
    both = build_product(other_cat, "occ-rec")
    both.product.occasions.add(occ)
    both.product.recipients.add(rec)
    nothing = build_product(other_cat, "nothing")
    hidden = build_product(cat, "hidden")
    Product.objects.filter(pk=hidden.product.pk).update(active=False)
    found, _ = find_public_product("main", "it")
    rel = related_products(found, lang="it")
    assert [c.slug for c in rel] == ["same-cat", "occ-rec", "occ-only", "nothing"]
    assert main.product.pk not in {c.product_id for c in rel}
    assert nothing.product.pk in {c.product_id for c in rel}
    assert same_cat.product.pk == rel[0].product_id


def test_related_is_capped_at_six(cat):
    for i in range(8):
        build_product(cat, f"p{i}")
    found, _ = find_public_product("p0", "it")
    assert len(related_products(found, lang="it")) == 6
