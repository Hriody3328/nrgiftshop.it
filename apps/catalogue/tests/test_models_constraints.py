"""T01 (CHECK constraints) and T02 (UNIQUE constraints), enforced by the database itself."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.catalogue.models import (
    Category,
    OptionValue,
    Product,
    ProductOption,
    Variant,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def category() -> Category:
    return Category.objects.create(slug="fiori", name_it="Fiori")


@pytest.fixture
def product(category: Category) -> Product:
    return Product.objects.create(slug_it="rosa", slug_en="rosa", name_it="Rosa", category=category)


def _variant(product: Product, sku: str = "NR-00001", **kw: object) -> Variant:
    return Variant.objects.create(product=product, sku=sku, **kw)  # type: ignore[arg-type]


def _fails(fn) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        fn()


@pytest.fixture
def value(product: Product) -> OptionValue:
    option = ProductOption.objects.create(product=product, position=1, name_it="Taglia")
    return OptionValue.objects.create(option=option, value_it="S")


# --- T01: CHECK ---------------------------------------------------------


def test_valid_variant_is_accepted(product: Product) -> None:
    v = _variant(product, price=Decimal("10.00"), compare_at_price=Decimal("12.00"), active=True)
    assert v.pk


@pytest.mark.parametrize("price", [Decimal("0"), Decimal("-1.00")])
def test_price_must_be_positive(product: Product, price: Decimal) -> None:
    _fails(lambda: _variant(product, price=price))


def test_compare_at_must_exceed_price(product: Product) -> None:
    _fails(lambda: _variant(product, price=Decimal("10"), compare_at_price=Decimal("10")))


def test_compare_at_needs_price(product: Product) -> None:
    _fails(lambda: _variant(product, compare_at_price=Decimal("10")))


def test_active_variant_needs_price(product: Product) -> None:
    _fails(lambda: _variant(product, active=True))


def test_value2_needs_value1(product: Product, value: OptionValue) -> None:
    _fails(lambda: _variant(product, value2=value))


@pytest.mark.parametrize("sku", ["ab-001", "NR", "-ABC", "NR 001"])
def test_bad_sku_refused(product: Product, sku: str) -> None:
    _fails(lambda: _variant(product, sku=sku))


@pytest.mark.parametrize("name", ["", "   "])
def test_blank_name_it_refused(category: Category, name: str) -> None:
    _fails(
        lambda: Product.objects.create(slug_it="x", slug_en="x", name_it=name, category=category)
    )
    _fails(lambda: Category.objects.create(slug="y", name_it=name))


def test_option_position_3_refused(product: Product) -> None:
    _fails(lambda: ProductOption.objects.create(product=product, position=3, name_it="X"))


def test_rating_avg_range(category: Category) -> None:
    _fails(
        lambda: Product.objects.create(
            slug_it="r", slug_en="r", name_it="R", category=category, rating_avg=Decimal("5.01")
        )
    )


def test_orm_update_cannot_bypass_checks(product: Product) -> None:
    v = _variant(product, price=Decimal("10"))
    _fails(lambda: Variant.objects.filter(pk=v.pk).update(price=Decimal("-5")))


# --- T02: UNIQUE --------------------------------------------------------


def test_second_valueless_variant_refused(product: Product) -> None:
    _variant(product, "NR-00001")
    _fails(lambda: _variant(product, "NR-00002"))


def test_same_value_combination_refused(product: Product, value: OptionValue) -> None:
    _variant(product, "NR-00001", value1=value)
    _fails(lambda: _variant(product, "NR-00002", value1=value))


def test_second_default_refused(product: Product, value: OptionValue) -> None:
    _variant(product, "NR-00001", is_default=True)
    _fails(lambda: _variant(product, "NR-00002", value1=value, is_default=True))


def test_default_allowed_on_other_product(category: Category, product: Product) -> None:
    other = Product.objects.create(slug_it="o", slug_en="o", name_it="O", category=category)
    _variant(product, "NR-00001", is_default=True)
    assert _variant(other, "NR-00002", is_default=True).pk


def test_duplicate_sku_refused(category: Category, product: Product) -> None:
    other = Product.objects.create(slug_it="o", slug_en="o", name_it="O", category=category)
    _variant(product, "NR-00001")
    _fails(lambda: _variant(other, "NR-00001"))


def test_duplicate_slugs_refused(category: Category, product: Product) -> None:
    _fails(
        lambda: Product.objects.create(slug_it="rosa", slug_en="z", name_it="A", category=category)
    )
    _fails(
        lambda: Product.objects.create(slug_it="z", slug_en="rosa", name_it="A", category=category)
    )


def test_duplicate_option_position_refused(product: Product, value: OptionValue) -> None:
    _fails(lambda: ProductOption.objects.create(product=product, position=1, name_it="Altro"))


def test_duplicate_option_value_refused(value: OptionValue) -> None:
    _fails(lambda: OptionValue.objects.create(option=value.option, value_it="S"))


# --- on_delete ----------------------------------------------------------


def test_used_value_cannot_be_deleted_but_product_cascades(
    product: Product, value: OptionValue
) -> None:
    from django.db.models import RestrictedError

    _variant(product, value1=value)
    with pytest.raises(RestrictedError):
        value.delete()
    product.delete()
    assert not Variant.objects.exists()
    assert not OptionValue.objects.exists()
