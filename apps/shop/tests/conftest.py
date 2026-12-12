import io
from collections.abc import Callable
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.shop import hooks
from apps.shop.models import ShippingMethod, ShopSettings
from apps.shop.services.settings import PaymentsInput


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
def isolated_hooks():
    """Snapshot / restore the hook registry (notify registers its alert in ready())."""
    saved = hooks.registered_hooks()
    yield
    hooks.restore_hooks(saved)


@pytest.fixture
def shop(db) -> ShopSettings:
    """The seeded rows (recreated when a transactional test flushed them)."""
    row, _ = ShopSettings.objects.get_or_create(pk=1)
    for code, fee, sort in (("standard", "5.90", 0), ("express", "9.90", 1), ("pickup", "0.00", 2)):
        ShippingMethod.objects.get_or_create(
            code=code,
            defaults={"name_it": code.title(), "name_en": code.title(), "fee": fee, "sort": sort},
        )
    return row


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
def make_upload() -> Callable[..., SimpleUploadedFile]:
    def _make(size=(60, 80), fmt="PNG", name="logo.png", exif: Image.Exif | None = None):
        buf = io.BytesIO()
        kwargs = {"exif": exif} if exif is not None else {}
        Image.new("RGB", size, (200, 30, 30)).save(buf, format=fmt, **kwargs)
        return SimpleUploadedFile(name, buf.getvalue())

    return _make


@pytest.fixture
def payments_input() -> Callable[..., PaymentsInput]:
    def _make(**kw) -> PaymentsInput:
        base = {
            "option_b_enabled": True,
            "option_c_enabled": True,
            "deposit_pct": 30,
            "deposit_min": Decimal("10.00"),
            "deposit_full_below": Decimal("0.00"),
            "auto_confirm_on_deposit": True,
            "pay_later_limit": Decimal("150.00"),
            "purchase_rates_include_vat": True,
            "cod_caps": "",
        }
        return PaymentsInput(**{**base, **kw})

    return _make
