"""Shared fixtures of the stock portal tests (`from .stock_fixtures import *`). They do NOT clear
the catalogue hook registry: stock's hooks (variant created, delete blocker) stay live (M9)."""

import copy
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.catalogue.models import Category, Product, Variant
from apps.catalogue.services import options, products, variants
from apps.shop.models import ShopSettings
from apps.stock.models import Supplier
from apps.stock.tests.purchase_helpers import receive as _receive

COST = "17.31"  # a unique cost string: it must never reach a staff page it should not
COST_B = "23.47"


@pytest.fixture
def owner(make_user):
    user = make_user("owner@example.test", "owner")
    user.language = "en"
    user.full_name = "Olga Owner"
    user.save(update_fields=["language", "full_name"])
    return user


@pytest.fixture
def staff(make_user):
    user = make_user("staff@example.test", "staff")
    user.language = "en"
    user.full_name = "Sam Staff"
    user.save(update_fields=["language", "full_name"])
    return user


@pytest.fixture
def staff2(make_user):
    user = make_user("staff2@example.test", "staff")
    user.language = "en"
    user.full_name = "Sue Second"
    user.save(update_fields=["language", "full_name"])
    return user


@pytest.fixture
def customer(make_user):
    return make_user("cust@example.test", "customer")


def _client(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def owner_client(owner) -> Client:
    return _client(owner)


@pytest.fixture
def staff_client(staff) -> Client:
    return _client(staff)


@pytest.fixture
def staff2_client(staff2) -> Client:
    return _client(staff2)


@pytest.fixture
def customer_client(customer) -> Client:
    return _client(customer)


@pytest.fixture
def shop_settings(db) -> ShopSettings:
    row, _ = ShopSettings.objects.get_or_create(pk=1)
    return row


@pytest.fixture(autouse=True)
def settings_row(shop_settings):
    """Every stock page reads the settings row (IVA mode)."""


@pytest.fixture
def category(db) -> Category:
    return Category.objects.get_or_create(
        slug="fiori", defaults={"name_it": "Fiori", "name_en": "Flowers"}
    )[0]


@pytest.fixture
def make_product(owner, category) -> Callable[..., Product]:
    def _make(name="Rosa", **kw) -> Product:
        kw.setdefault("price", Decimal("10.00"))
        return products.create_product(actor=owner, category=category, name_it=name, **kw)

    return _make


@pytest.fixture
def variant(make_product) -> Variant:
    return make_product("Rosa").variants.get()


@pytest.fixture
def variant2(make_product) -> Variant:
    return make_product("Tulipano").variants.get()


@pytest.fixture
def multi_variants(owner, make_product) -> list[Variant]:
    """A product with two variants (Taglia S / M): the find sheet shows chips for it."""
    product = make_product("Scatola")
    options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
    variants.generate_variants(product, actor=owner)
    return list(product.variants.order_by("pk"))


@pytest.fixture
def supplier(owner) -> Supplier:
    return Supplier.objects.create(name="Fiorita Srl", phone="+39061234567", created_by=owner)


@pytest.fixture
def receive() -> Callable[..., object]:
    return _receive


@pytest.fixture
def strict_templates(settings):
    """Unresolved template variables render as INVALID<name> (T10)."""
    templates = copy.deepcopy(settings.TEMPLATES)
    templates[0]["OPTIONS"]["string_if_invalid"] = "INVALID%s"
    settings.TEMPLATES = templates


def age(purchase, hours: float) -> None:
    """Make a purchase `hours` old (created_at is a default, so a fake clock cannot reach it)."""
    from apps.stock.models import Purchase

    Purchase.objects.filter(pk=purchase.pk).update(
        created_at=timezone.now() - timedelta(hours=hours)
    )
