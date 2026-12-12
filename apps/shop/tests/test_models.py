"""T1 singleton, T2 seed, T3 CHECK / UNIQUE constraints, T15 not in the admin."""

from decimal import Decimal

import pytest
from django.contrib import admin
from django.db import IntegrityError, transaction

from apps.accounts.sites import OwnerAdminSite  # noqa: F401  (admin site is set up on import)
from apps.shop.models import CapZone, ShippingMethod, ShopSettings

pytestmark = pytest.mark.django_db


def _fails(fn) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        fn()


def _bad_setting(shop: ShopSettings, **kw) -> None:
    def run() -> None:
        ShopSettings.objects.filter(pk=1).update(**kw)

    _fails(run)


def test_t1_only_row_id_1_can_exist(shop):
    assert ShopSettings.objects.count() == 1
    _fails(lambda: ShopSettings.objects.create(id=2))
    _fails(lambda: ShopSettings.objects.create(id=1))  # duplicate pk


def test_t2_seed_values():
    s = ShopSettings.objects.get(pk=1)
    assert (s.free_shipping_threshold, s.deposit_pct, s.deposit_min) == (
        Decimal("60.00"),
        30,
        Decimal("10.00"),
    )
    assert (s.deposit_full_below, s.pay_later_limit) == (Decimal("0.00"), Decimal("150.00"))
    assert s.auto_confirm_on_deposit and s.purchase_rates_include_vat
    assert s.option_a_enabled and s.option_b_enabled and s.option_c_enabled
    assert s.shop_info_updated_at and s.shipping_updated_at and s.payments_updated_at
    fees = {m.code: m.fee for m in ShippingMethod.objects.all()}
    assert fees == {
        "standard": Decimal("5.90"),
        "express": Decimal("9.90"),
        "pickup": Decimal("0.00"),
    }
    assert CapZone.objects.count() == 0


@pytest.mark.parametrize(
    "kw",
    [
        {"shop_name": "  "},
        {"vat_number": "123"},
        {"address_cap": "123"},
        {"address_province": "fi"},
        {"free_shipping_threshold": Decimal("0")},
        {"free_shipping_threshold": Decimal("-1")},
        {"option_a_enabled": False, "option_b_enabled": False, "option_c_enabled": False},
        {"deposit_pct": 101},
        {"deposit_min": Decimal("-1")},
        {"deposit_full_below": Decimal("-0.01")},
        {"pay_later_limit": Decimal("0")},
        {"deposit_min": Decimal("0.50")},  # B is on: A4 floor 1.00
    ],
)
def test_t3_settings_checks(shop, kw):
    _bad_setting(shop, **kw)


def test_t3_option_b_off_allows_zero_deposit_minimum(shop):
    ShopSettings.objects.filter(pk=1).update(option_b_enabled=False, deposit_min=Decimal("0"))
    assert ShopSettings.objects.get(pk=1).deposit_min == 0


def test_t3_method_checks(shop):
    std = ShippingMethod.objects.get(code="standard")
    _fails(lambda: ShippingMethod.objects.filter(pk=std.pk).update(fee=Decimal("-1")))
    _fails(lambda: ShippingMethod.objects.filter(pk=std.pk).update(name_it=" "))
    _fails(lambda: ShippingMethod.objects.filter(pk=std.pk).update(cutoff_time="10:00"))
    _fails(lambda: ShippingMethod.objects.create(code="standard", name_it="x"))  # UNIQUE


def test_t3_cap_checks():
    CapZone.objects.create(kind="express", cap="50100")
    _fails(lambda: CapZone.objects.create(kind="express", cap="50100"))
    CapZone.objects.create(kind="cod", cap="50100")  # other kind is fine
    _fails(lambda: CapZone.objects.create(kind="cod", cap="5010"))
    _fails(lambda: CapZone.objects.create(kind="other", cap="50100"))


def test_t15_shop_models_are_not_in_the_admin():
    for model in (ShopSettings, ShippingMethod, CapZone):
        assert model not in admin.site._registry
