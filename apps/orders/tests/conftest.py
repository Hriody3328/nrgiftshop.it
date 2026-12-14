from collections.abc import Callable
from decimal import Decimal

import pytest

from apps.catalogue.models import Category, Product, Variant
from apps.catalogue.services import products


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def staff(make_user):
    return make_user("staff@example.test", "staff")


@pytest.fixture
def customer(make_user):
    return make_user("cust@example.test", "customer")


@pytest.fixture
def category(db) -> Category:
    return Category.objects.get_or_create(
        slug="fiori", defaults={"name_it": "Fiori", "name_en": "Flowers"}
    )[0]


@pytest.fixture
def make_product(owner, category) -> Callable[..., Product]:
    def _make(name="Rosa", **kw) -> Product:
        kw.setdefault("price", Decimal("25.00"))
        return products.create_product(actor=owner, category=category, name_it=name, **kw)

    return _make


@pytest.fixture
def variant(make_product) -> Variant:
    return make_product("Rosa").variants.get()


@pytest.fixture
def variant2(make_product) -> Variant:
    return make_product("Tulipano").variants.get()


@pytest.fixture
def shop_ready(db):
    """Settings row and the three shipping methods (a transactional test flushes the seed)."""
    from apps.shop.models import ShippingMethod, ShopSettings

    ShopSettings.objects.get_or_create(pk=1)
    for code, fee, sort in (("standard", "5.90", 0), ("express", "9.90", 1), ("pickup", "0.00", 2)):
        ShippingMethod.objects.get_or_create(
            code=code,
            defaults={"name_it": code, "name_en": code, "fee": Decimal(fee), "sort": sort},
        )
