"""T16 (constant query counts), T17 (filters / sort), T18 (cards), export, history."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.catalogue import selectors
from apps.catalogue.models import Category, Product
from apps.catalogue.selectors import card_from_values
from apps.catalogue.services import options, prices, products, variants
from apps.catalogue.services.prices import FROM_PRODUCT

pytestmark = pytest.mark.django_db


def _names(**kw) -> list[str]:
    return [p.name_it for p in selectors.product_list(**kw)]


# --- T17 ----------------------------------------------------------------


def test_search_name_it_en_and_sku(owner, make_product):
    rose = make_product("Rosa rossa")
    products.update_product(rose, actor=owner, loaded_at=rose.updated_at, name_en="Red rose")
    make_product("Tulipano", sku="TULIP-9")
    assert _names(q="rossa") == ["Rosa rossa"]
    assert _names(q="red rose") == ["Rosa rossa"]
    assert _names(q="tulip-9") == ["Tulipano"]
    assert _names(q="zzz") == []


def test_filters_status_category_tags(owner, staff, make_product, category, photo):
    live = make_product("Live")
    photo(live)
    products.set_product_active(live, True, actor=owner)
    make_product("Off", is_new=True)
    make_product("Pinned", is_bestseller_pin=True, is_demo=True)
    products.create_product(actor=staff, category=category, name_it="Senza prezzo")
    other = Category.objects.create(slug="casa", name_it="Casa")
    products.create_product(actor=owner, category=other, name_it="Lampada", price="5")
    assert _names(status="active") == ["Live"]
    assert "Live" not in _names(status="inactive")
    assert _names(status="no_price") == ["Senza prezzo"]
    assert _names(status="demo") == ["Pinned"]
    assert _names(tag="new") == ["Off"] and _names(tag="pin") == ["Pinned"]
    assert _names(category=other.pk) == ["Lampada"]


def test_annotations_and_price_sort_use_active_variant_prices(owner, make_product):
    cheap = make_product("Cheap", price="5")
    dear = make_product("Dear", price="50")
    options.add_option(dear, actor=owner, name_it="Taglia", values=["S", "M"])
    extra = variants.generate_variants(dear, actor=owner)[0]
    prices.set_variant_price(extra, "80", None, actor=owner, source=FROM_PRODUCT)
    listing = {p.name_it: p for p in selectors.product_list(sort="price")}
    assert listing["Dear"].price_min == Decimal("50.00")
    assert listing["Dear"].price_max == Decimal("80.00") and listing["Dear"].variant_count == 2
    assert listing["Cheap"].needs_price is False
    assert _names(sort="price") == ["Cheap", "Dear"] and _names(sort="-price") == ["Dear", "Cheap"]
    assert _names(sort="-name") == ["Dear", "Cheap"] and cheap and _names(sort="bogus")


def test_inactive_variant_price_does_not_lower_min(owner, make_product):
    product = make_product(price="20")
    opt = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    spare = variants.add_variant(
        product, actor=owner, source=FROM_PRODUCT, value1=opt.values.get(value_it="M"), price="1"
    )
    assert spare.active is False
    listed = selectors.product_list().get(pk=product.pk)
    assert listed.price_min == Decimal("20.00") and listed.price_max == Decimal("20.00")


def test_sort_newest(owner, make_product):
    make_product("Vecchio", created_at=timezone.now() - timedelta(days=90))
    make_product("Nuovo")
    assert _names(sort="-created") == ["Nuovo", "Vecchio"]


# --- T18 ----------------------------------------------------------------


def test_badge_order_sale_then_new_then_top():
    base = {"name_it": "X", "prices": [Decimal("10")]}
    sale = card_from_values(**base, compare_at=Decimal("20"), is_new=True, is_pin=True)
    assert (sale.badge, sale.sale_pct, sale.compare_at) == ("sale", 50, Decimal("20"))
    assert card_from_values(**base, is_new=True, is_pin=True).badge == "new"
    assert card_from_values(**base, is_pin=True).badge == "top"
    assert card_from_values(**base).badge is None
    fresh = card_from_values(**base, created_at=timezone.now() - timedelta(days=29))
    stale = card_from_values(**base, created_at=timezone.now() - timedelta(days=31))
    assert fresh.badge == "new" and stale.badge is None


def test_price_from_and_varies():
    one = card_from_values(name_it="X", prices=[Decimal("10")])
    many = card_from_values(name_it="X", prices=[Decimal("12"), Decimal("10"), Decimal("12")])
    same = card_from_values(name_it="X", prices=[Decimal("10"), Decimal("10")])
    assert (one.price_from, one.price_varies) == (Decimal("10"), False)
    assert (many.price_from, many.price_varies) == (Decimal("10"), True)
    assert same.price_varies is False
    none = card_from_values(name_it="X")
    assert none.price_from is None and none.badge is None


def test_english_falls_back_to_italian():
    card = card_from_values(
        name_it="Rosa", name_en="", category_it="Fiori", category_en="Flowers", lang="en"
    )
    assert (card.name, card.category) == ("Rosa", "Flowers")
    full = card_from_values(name_it="Rosa", name_en="Rose", lang="en")
    assert full.name == "Rose" and card_from_values(name_it="Rosa", name_en="Rose").name == "Rosa"


def test_product_cards_from_real_products(owner, make_product, photo):
    product = make_product("Rosa", price="10")
    prices.set_variant_price(product.variants.get(), "10", "20", actor=owner, source=FROM_PRODUCT)
    photo(product)
    products.set_product_active(product, True, actor=owner)
    (card,) = selectors.product_cards(selectors.product_list())
    assert card.badge == "sale" and card.sale_pct == 50 and card.active
    assert card.image_url.endswith(".webp") and card.thumb_url.endswith("_card.webp")
    assert card.slug == "rosa" and card.product_id == product.pk
    assert selectors.product_cards([], lang="en") == []


# --- T16 ----------------------------------------------------------------


def _count(fn) -> int:
    with CaptureQueriesContext(connection) as ctx:
        fn()
    return len(ctx)


def _fill(owner, make_product, photo, n: int, start: int) -> None:
    for i in range(start, start + n):
        product = make_product(f"Prodotto {i}")
        photo(product)
        options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
        variants.generate_variants(product, actor=owner)


def test_query_counts_are_constant(owner, make_product, photo):
    def table():
        list(selectors.product_list())

    def site():
        selectors.product_cards(selectors.product_list())

    def edit():
        p = selectors.product_detail(Product.objects.first().pk)
        (
            list(p.images.all()),
            list(p.variants.all()),
            [list(o.values.all()) for o in p.options.all()],
        )

    def export():
        list(selectors.export_rows())

    _fill(owner, make_product, photo, 3, 0)
    small = [_count(f) for f in (table, site, edit, export)]
    _fill(owner, make_product, photo, 12, 3)
    large = [_count(f) for f in (table, site, edit, export)]
    assert small == large, (small, large)


# --- export / checks / history ----------------------------------------


def test_export_rows_one_per_variant_and_filtered(owner, make_product):
    a, b = make_product("Alfa"), make_product("Beta")
    options.add_option(a, actor=owner, name_it="Taglia", values=["S", "M"])
    variants.generate_variants(a, actor=owner)
    rows = list(selectors.export_rows())
    assert len(rows) == 3 and rows[0][3] == "Taglia: S"
    assert len(selectors.EXPORT_HEADER) == len(rows[0])
    assert [r[1] for r in selectors.export_rows(ids=[b.pk])] == ["Beta"]
    assert {r[1] for r in selectors.export_rows(q="alf")} == {"Alfa"}
    filtered_ids = {p.pk for p in selectors.product_list(q="alf")}
    assert {r[0] for r in selectors.export_rows(q="alf")} == {
        v.sku for p in Product.objects.filter(pk__in=filtered_ids) for v in p.variants.all()
    }


def test_products_with_bad_default_and_history(owner, make_product):
    product = make_product()
    assert not selectors.products_with_bad_default().exists()
    product.variants.update(is_default=False)  # break it behind the services' back
    assert list(selectors.products_with_bad_default()) == [product]
    actions = [r.action for r in selectors.product_history(product.pk)]
    assert "catalogue.product_created" in actions
    assert selectors.product_history(product.pk).first().actor == owner


def test_term_list_unknown_kind():
    with pytest.raises(ValueError):
        selectors.term_list("nope")


def test_product_detail_missing_and_present(make_product):
    assert selectors.product_detail(999999) is None
    assert selectors.product_detail(make_product().pk).name_it == "Rosa"
