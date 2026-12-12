"""Shared fixtures of the catalogue portal tests (`from .catalogue_fixtures import *`)."""

import io
from collections.abc import Callable
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from PIL import Image

from apps.catalogue import hooks
from apps.catalogue.models import Category, Occasion, Product, Variant
from apps.catalogue.services import images, products


@pytest.fixture(autouse=True)
def public_media(settings, tmp_path):
    """Media of every test goes to its own temp folder, never to ./media."""
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "public"), "base_url": "/media/"},
        },
    }


@pytest.fixture(autouse=True)
def clean_hooks():
    """Snapshot, clear, restore: stock's hooks (registered in ready()) survive the test."""
    saved = hooks.registered_hooks()
    hooks.clear_hooks()
    yield
    hooks.restore_hooks(saved)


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
def owner_client(owner) -> Client:
    client = Client()
    client.force_login(owner)
    return client


@pytest.fixture
def staff_client(staff) -> Client:
    client = Client()
    client.force_login(staff)
    return client


@pytest.fixture
def category(db) -> Category:
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


@pytest.fixture
def occasion(db) -> Occasion:
    return Occasion.objects.create(slug="natale", name_it="Natale")


@pytest.fixture
def make_upload() -> Callable[..., SimpleUploadedFile]:
    def _make(size=(60, 80), fmt="PNG", name="photo.png"):
        buf = io.BytesIO()
        Image.new("RGB", size, (200, 30, 30)).save(buf, format=fmt)
        return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")

    return _make


@pytest.fixture
def make_product(owner, category, make_upload) -> Callable[..., Product]:
    """A product made by the owner: one priced default variant; `photo=True` adds an image."""

    def _make(name="Rosa", *, photo=False, active=False, price=Decimal("10.00"), **kw) -> Product:
        product = products.create_product(
            actor=owner, category=category, name_it=name, price=price, **kw
        )
        if photo or active:
            images.add_product_image(product, make_upload(), actor=owner)
        if active:
            products.set_product_active(product, True, actor=owner)
        return Product.objects.get(pk=product.pk)

    return _make


@pytest.fixture
def fast_products(category):
    """Many products without images, straight through the ORM (for paging and query counts)."""

    def _make(count: int, prefix: str = "Item") -> list[Product]:
        made = []
        for i in range(count):
            p = Product.objects.create(
                category=category,
                name_it=f"{prefix} {i:03d}",
                slug_it=f"{prefix.lower()}-{i:03d}",
                slug_en=f"{prefix.lower()}-{i:03d}",
            )
            Variant.objects.create(
                product=p,
                sku=f"{prefix[:3].upper()}-{i:04d}",
                price=Decimal("5.00"),
                is_default=True,
            )
            made.append(p)
        return made

    return _make


HX = {"HTTP_HX_REQUEST": "true"}
