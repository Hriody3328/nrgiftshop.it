"""plan-003 P5: shop cards (sold_out from stock, language slug, fixed query count)."""

import uuid
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.catalogue.models import Category, Product, Variant
from apps.catalogue.public_selectors import public_products
from apps.catalogue.services import products
from apps.stock.selectors.stock import annotate_product_stock
from apps.stock.services._common import SYSTEM
from apps.stock.services.purchases import LineInput, receive_purchase
from apps.storefront.selectors.cards import ShopCard, shop_cards

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def make_live(owner):
    category = Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")

    def _make(name, qty=5, **kw) -> Product:
        product = products.create_product(
            actor=owner, category=category, name_it=name, price=Decimal("10.00"), **kw
        )
        Product.objects.filter(pk=product.pk).update(active=True)
        variant = Variant.objects.get(product=product)
        Variant.objects.filter(pk=variant.pk).update(active=True)
        if qty:
            receive_purchase(
                actor=SYSTEM,
                entry_key=uuid.uuid4(),
                supplier_id=None,
                date=timezone.localdate(),
                lines=[LineInput(variant.pk, qty, Decimal("1.00"))],
            )
        return product

    return _make


def test_sold_out_follows_stock(make_live):
    make_live("In stock", qty=5)
    make_live("Empty", qty=0)
    qs = annotate_product_stock(public_products()).order_by("name_it")
    cards = shop_cards(qs, lang="it")
    assert [(c.card.name, c.sold_out) for c in cards] == [("Empty", True), ("In stock", False)]
    assert all(isinstance(c, ShopCard) for c in cards)


def test_unannotated_qs_gets_stock_and_lang_slug(owner, make_live):
    product = make_live("Rosa rossa", qty=2)
    products.update_product(product, actor=owner, loaded_at=product.updated_at, name_en="Red rose")
    product.refresh_from_db()
    (card,) = shop_cards(public_products(), lang="en")
    assert card.slug == product.slug_en and card.product_id == product.pk
    assert card.card.name == "Red rose" and not card.sold_out
    (card_it,) = shop_cards(public_products(), lang="it")
    assert card_it.slug == product.slug_it


def test_sliced_qs_and_empty(make_live):
    for i in range(3):
        make_live(f"P{i}")
    assert len(shop_cards(public_products().order_by("name_it")[:2], lang="it")) == 2
    assert shop_cards(public_products().none(), lang="it") == []


def test_fixed_query_count(make_live, django_assert_max_num_queries):
    for i in range(3):
        make_live(f"A{i}")
    for i in range(20):
        make_live(f"B{i}")
    qs = annotate_product_stock(public_products()).order_by("name_it")
    with django_assert_max_num_queries(5):
        assert len(shop_cards(qs, lang="it")) == 23
