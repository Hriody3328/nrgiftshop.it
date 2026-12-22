"""plan-003 P3: the public stock state (never -> out, hint only for low) and seed_demo_stock."""

from decimal import Decimal

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import F

from apps.catalogue.models import Product, Variant
from apps.stock.models import PayState, Purchase, StockLot, Supplier, VariantStock
from apps.stock.selectors.stock import PublicStock, public_variant_stock

pytestmark = pytest.mark.django_db


def sell(variant, lot, qty):
    """Take units out of a lot, keeping the counter and the lot consistent (trigger H1)."""
    StockLot.objects.filter(pk=lot.pk).update(qty_left=F("qty_left") - qty)
    VariantStock.objects.filter(pk=variant.pk).update(on_hand=F("on_hand") - qty)
    lot.refresh_from_db()


def test_states(variant, make_lot):
    # threshold is 3 by default
    assert public_variant_stock([variant.pk])[variant.pk] == PublicStock("out", None)  # never

    lot = make_lot(variant, qty=10)
    assert public_variant_stock([variant.pk])[variant.pk] == PublicStock("ok", None)

    sell(variant, lot, 7)  # 3 left = threshold
    assert public_variant_stock([variant.pk])[variant.pk] == PublicStock("low", 3)
    Variant.objects.filter(pk=variant.pk).update(low_stock_threshold=0)
    assert public_variant_stock([variant.pk])[variant.pk] == PublicStock("ok", None)
    sell(variant, lot, 3)
    assert public_variant_stock([variant.pk])[variant.pk] == PublicStock("out", None)  # 0 left


def test_one_query_and_unknown_ids(variant, variant2, make_lot, django_assert_num_queries):
    make_lot(variant, qty=9)
    with django_assert_num_queries(1):
        result = public_variant_stock([variant.pk, variant2.pk, 999999])
    assert set(result) == {variant.pk, variant2.pk}
    assert result[variant2.pk].state == "out"


def test_no_cost_or_number_leaks(variant, make_lot):
    make_lot(variant, qty=50, cost="7.00")
    stock = public_variant_stock([variant.pk])[variant.pk]
    assert set(vars(stock)) == {"state", "available_hint"}
    assert stock.available_hint is None


# ---- seed_demo_stock ----------------------------------------------------------------------------


def _demo(make_product, name="Demo rosa"):
    product = make_product(name, is_demo=True)
    Product.objects.filter(pk=product.pk).update(active=True)
    Variant.objects.filter(product=product).update(active=True)
    return product.variants.get()


def test_seed_refuses_without_debug(settings, make_product):
    settings.DEBUG = False
    _demo(make_product)
    with pytest.raises(CommandError):
        call_command("seed_demo_stock")
    assert not StockLot.objects.exists()


def test_seed_works_when_rates_are_typed_without_iva(settings, make_product, shop_settings):
    """plan-018: rates without IVA need a bill total; the demo purchase carries one.

    It stays unpaid: plan-020 removed "Paid now"."""
    settings.DEBUG = False
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    _demo(make_product)
    call_command("seed_demo_stock", "--force", "--qty", "3")
    purchase = Purchase.objects.get()
    assert not purchase.rates_include_vat
    assert purchase.bill_total == Decimal("15.00")  # 3 x 5.00
    assert purchase.pay_state == PayState.UNPAID


def test_seed_only_demo_active_and_idempotent(settings, make_product, variant):
    settings.DEBUG = False
    demo = _demo(make_product)
    real = variant  # not a demo product
    call_command("seed_demo_stock", "--force", "--qty", "4")
    assert StockLot.objects.filter(variant=demo, qty_in=4).count() == 1
    assert not StockLot.objects.filter(variant=real).exists()
    assert Supplier.objects.filter(name="Demo").count() == 1
    call_command("seed_demo_stock", "--force", "--qty", "4")
    assert StockLot.objects.filter(variant=demo).count() == 1
    assert Supplier.objects.filter(name="Demo").count() == 1


def test_seed_default_qty(settings, make_product):
    settings.DEBUG = True
    demo = _demo(make_product)
    call_command("seed_demo_stock")
    assert public_variant_stock([demo.pk])[demo.pk] == PublicStock("ok", None)
    assert StockLot.objects.get(variant=demo).qty_in == 8


def test_seed_refuses_on_production_even_with_force(settings):
    settings.IS_PRODUCTION = True
    with pytest.raises(CommandError, match="production"):
        call_command("seed_demo_stock", "--force")
