import io
from collections.abc import Callable
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.catalogue import hooks
from apps.catalogue.models import Category, Product
from apps.catalogue.services import images, products


@pytest.fixture(autouse=True)
def public_media(settings, tmp_path):
    """Every test writes media into its own temp folder, never into ./media."""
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
def category(db) -> Category:
    return Category.objects.create(slug="fiori", name_it="Fiori", name_en="Flowers")


@pytest.fixture
def make_upload() -> Callable[..., SimpleUploadedFile]:
    def _make(size=(60, 80), fmt="PNG", name="photo.png", exif: Image.Exif | None = None):
        buf = io.BytesIO()
        kwargs = {"exif": exif} if exif is not None else {}
        Image.new("RGB", size, (200, 30, 30)).save(buf, format=fmt, **kwargs)
        return SimpleUploadedFile(name, buf.getvalue())

    return _make


@pytest.fixture
def make_product(owner, category) -> Callable[..., Product]:
    """Product created by the owner with one priced (active) default variant."""

    def _make(name="Rosa", **kw) -> Product:
        kw.setdefault("price", Decimal("10.00"))
        return products.create_product(actor=owner, category=category, name_it=name, **kw)

    return _make


@pytest.fixture
def photo(make_upload, owner) -> Callable[[Product], object]:
    def _add(product: Product):
        return images.add_product_image(product, make_upload(), actor=owner)

    return _add
