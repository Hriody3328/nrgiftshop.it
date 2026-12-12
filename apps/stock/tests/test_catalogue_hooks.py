"""T3: variant-created hook, delete blocker, duplicate product, backfill, registry restore."""

import importlib
import uuid
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from django.db import connection, transaction
from django.utils import timezone

from apps.catalogue import hooks
from apps.catalogue.errors import InUseError
from apps.catalogue.models import Variant
from apps.catalogue.services import products, variants
from apps.stock.catalogue_hooks import on_variant_created, variants_in_use
from apps.stock.checks import register_check, registered_checks, restore_checks, run_checks
from apps.stock.models import (
    DamagedLot,
    MovementKind,
    PurchaseLine,
    StockLot,
    StockMovement,
    VariantStock,
)
from apps.stock.services.locks import lock_stock

pytestmark = pytest.mark.django_db


def test_new_variant_gets_a_zero_stock_row(make_product):
    product = make_product("Rosa")
    row = VariantStock.objects.get(variant=product.variants.get())
    assert (row.on_hand, row.reserved, row.damaged) == (0, 0, 0)


def test_hook_is_idempotent(variant):
    on_variant_created(variant)
    on_variant_created(variant)
    assert VariantStock.objects.filter(variant=variant).count() == 1


def test_duplicate_product_gets_empty_rows_and_no_lots(owner, make_product, make_lot):
    product = make_product("Rosa")
    make_lot(product.variants.get(), 5)
    copy = products.duplicate_product(product, actor=owner)
    copied = copy.variants.get()
    row = VariantStock.objects.get(variant=copied)
    assert (row.on_hand, row.damaged) == (0, 0)
    assert not StockLot.objects.filter(variant=copied).exists()


def test_stock_hooks_are_registered_in_ready():
    created, blockers = hooks.registered_hooks()
    assert on_variant_created in created and variants_in_use in blockers
    config = django_apps.get_app_config("stock")
    config.ready()  # a second call must not register twice
    created2, blockers2 = hooks.registered_hooks()
    assert created2.count(on_variant_created) == 1 and blockers2.count(variants_in_use) == 1


def test_registry_snapshot_and_restore():
    saved = hooks.registered_hooks()
    hooks.clear_hooks()
    assert hooks.registered_hooks() == ([], [])
    hooks.restore_hooks(saved)
    assert hooks.registered_hooks() == saved


def test_zero_only_variant_deletes_and_its_row_cascades(owner, make_product, extra_variant):
    product = make_product("Rosa")
    extra = extra_variant(product)
    assert VariantStock.objects.filter(variant=extra).exists()
    variants.delete_variant(extra, actor=owner)
    assert not VariantStock.objects.filter(variant_id=extra.pk).exists()


def test_delete_product_without_history_works(owner, make_product):
    product = make_product("Rosa")
    vid = product.variants.get().pk
    products.delete_product(product, actor=owner)
    assert not Variant.objects.filter(pk=vid).exists()
    assert not VariantStock.objects.filter(variant_id=vid).exists()


def test_variant_with_a_lot_cannot_be_deleted(owner, make_product, make_lot, extra_variant):
    product = make_product("Rosa")
    extra = extra_variant(product)
    make_lot(extra, 3)
    with pytest.raises(InUseError) as err:
        variants.delete_variant(extra, actor=owner)
    assert "stock history" in err.value.reasons[0]
    with pytest.raises(InUseError):
        products.delete_product(product, actor=owner)
    assert Variant.objects.filter(pk=extra.pk).exists()


@pytest.mark.parametrize("kind", ["lot", "damaged", "movement", "line"])
def test_each_kind_of_history_blocks(kind, variant, make_lot, make_damaged, owner):
    from apps.stock.models import Purchase

    assert variants_in_use([variant.pk]) == []
    if kind == "lot":  # a bare adjustment lot: no purchase line, no movement
        with transaction.atomic():
            lock_stock([variant.pk])
            VariantStock.objects.filter(pk=variant.pk).update(on_hand=1)
            StockLot.objects.create(
                variant=variant,
                source="adjustment",
                received_on=timezone.localdate(),
                qty_in=1,
                qty_left=1,
                unit_cost=Decimal("1"),
                cost_includes_vat=True,
            )
        assert not PurchaseLine.objects.exists() and not StockMovement.objects.exists()
    elif kind == "damaged":
        make_damaged(make_lot(variant, 2), 1)
    elif kind == "movement":
        lot = make_lot(variant, 1)
        assert StockMovement.objects.filter(lot=lot, kind=MovementKind.PURCHASE_IN).exists()
    else:
        purchase = Purchase.objects.create(
            date=timezone.localdate(),
            rates_include_vat=True,
            entry_key=uuid.uuid4(),
            created_by=owner,
        )
        PurchaseLine.objects.create(
            purchase=purchase, variant=variant, qty=1, unit_cost=Decimal("1")
        )
    assert variants_in_use([variant.pk])
    assert DamagedLot.objects.exists() == (kind == "damaged")


def test_blocker_with_no_ids(db):
    assert variants_in_use([]) == []


def test_backfill_gives_every_variant_a_row_and_is_idempotent(variant, variant2):
    VariantStock.objects.all().delete()
    module = importlib.import_module("apps.stock.migrations.0003_backfill_variant_stock")
    module.backfill(django_apps, None)
    module.backfill(django_apps, None)
    assert VariantStock.objects.count() == Variant.objects.count()
    assert not VariantStock.objects.exclude(on_hand=0, damaged=0, reserved=0).exists()


def test_check_registry_snapshot_restore():
    saved = registered_checks()
    try:
        register_check(lambda: ["a"])
        fn = lambda: ["b"]  # noqa: E731
        register_check(fn)
        register_check(fn)
        assert run_checks()[-2:] == ["a", "b"] and registered_checks().count(fn) == 1
    finally:
        restore_checks(saved)
    assert registered_checks() == saved


def test_connection_is_postgresql():
    assert connection.vendor == "postgresql"
