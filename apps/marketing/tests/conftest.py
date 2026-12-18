from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.utils import timezone

from apps.catalogue.models import Category, Product, Variant
from apps.catalogue.services import products
from apps.marketing.models import Coupon
from apps.marketing.services.coupons import CouponInput, create_coupon
from apps.orders.tests.svc import stock_up


@pytest.fixture
def owner(make_user):
    return make_user("owner@example.test", "owner")


@pytest.fixture
def staff(make_user):
    return make_user("staff@example.test", "staff")


@pytest.fixture
def category(db) -> Category:
    return Category.objects.get_or_create(
        slug="fiori", defaults={"name_it": "Fiori", "name_en": "Flowers"}
    )[0]


@pytest.fixture
def make_product(owner, category) -> Callable[..., Product]:
    def _make(name="Rosa", **kw) -> Product:
        kw.setdefault("price", Decimal("25.00"))
        kw.setdefault("category", category)
        return products.create_product(actor=owner, name_it=name, **kw)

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


@pytest.fixture
def stocked(owner, variant, shop_ready):
    stock_up(owner, variant, 20)
    return variant


@pytest.fixture
def make_coupon(owner) -> Callable[..., Coupon]:
    """`make_coupon("CODE", kind=..., value=..., **CouponInput fields)` through the real service."""

    def _make(code: str = "NATALE10", **kw: Any) -> Coupon:
        kw.setdefault("name", f"Test {code}")
        kw.setdefault("kind", "percent")
        kw.setdefault("value", Decimal("10"))
        kw.setdefault("starts_at", timezone.now() - timedelta(days=1))
        return create_coupon(actor=owner, data=CouponInput(code=code, **kw))

    return _make
