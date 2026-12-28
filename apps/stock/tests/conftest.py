import uuid
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.catalogue import hooks
from apps.catalogue.models import Category, Product, Variant
from apps.catalogue.services import options, products, variants
from apps.catalogue.services.prices import FROM_PRODUCT
from apps.shop.models import ShopSettings
from apps.stock.catalogue_hooks import on_variant_created, variants_in_use
from apps.stock.models import (
    DamagedLot,
    LotSource,
    MovementKind,
    Purchase,
    PurchaseLine,
    StockLot,
    Supplier,
    VariantStock,
)
from apps.stock.services.locks import lock_stock
from apps.stock.services.movements import record

# Django runs `SET CONSTRAINTS ALL IMMEDIATE` at the end of every rolled-back test, so the
# deferred invariant trigger also fires there (no custom teardown fixture needed).


@pytest.fixture(autouse=True)
def stock_hooks_registered():
    """Both stock hooks must be live (registered in ready()); fixtures elsewhere restore them."""
    created, blockers = hooks.registered_hooks()
    assert on_variant_created in created, "stock variant-created hook is not registered"
    assert variants_in_use in blockers, "stock delete blocker is not registered"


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
def shop_settings(db) -> ShopSettings:
    """The settings row (get_or_create: a transactional test may have flushed it)."""
    row, _ = ShopSettings.objects.get_or_create(pk=1)
    return row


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
def extra_variant(owner) -> Callable[[Product], Variant]:
    """A second, deletable variant of a product (adds the option the first time)."""

    def _add(product: Product) -> Variant:
        option = options.add_option(product, actor=owner, name_it="Taglia", values=["S", "M"])
        return variants.add_variant(
            product, actor=owner, source=FROM_PRODUCT, value1=option.values.get(value_it="M")
        )

    return _add


@pytest.fixture
def variant2(make_product) -> Variant:
    return make_product("Tulipano").variants.get()


@pytest.fixture
def supplier(owner) -> Supplier:
    return Supplier.objects.create(name="Fiorita Srl", created_by=owner)


@pytest.fixture
def make_lot(owner) -> Callable[..., StockLot]:
    """A lot created the way the services do: counters, lot and movement in one transaction."""

    def _make(
        variant: Variant,
        qty: int = 5,
        cost: str = "10.00",
        received_on: date | None = None,
        *,
        vat: bool = True,
        supplier: Supplier | None = None,
        source: str = LotSource.PURCHASE,
    ) -> StockLot:
        received_on = received_on or timezone.localdate()
        with transaction.atomic():
            stock = lock_stock([variant.pk])[variant.pk]
            line = None
            if source == LotSource.PURCHASE:
                purchase = Purchase.objects.create(
                    supplier=supplier,
                    date=received_on,
                    rates_include_vat=vat,
                    entry_key=uuid.uuid4(),
                    created_by=owner,
                )
                line = PurchaseLine.objects.create(
                    purchase=purchase, variant=variant, qty=qty, unit_cost=Decimal(cost)
                )
            lot = StockLot.objects.create(
                variant=variant,
                purchase_line=line,
                source=source,
                received_on=received_on,
                qty_in=qty,
                qty_left=qty,
                unit_cost=Decimal(cost),
                cost_includes_vat=vat,
            )
            VariantStock.objects.filter(pk=stock.pk).update(on_hand=F("on_hand") + qty)
            record(
                kind=MovementKind.PURCHASE_IN if line else MovementKind.ADJUST_IN,
                variant_id=variant.pk,
                on_hand_delta=qty,
                damaged_delta=0,
                batch=uuid.uuid4(),
                user=owner,
                lot_id=lot.pk,
                purchase_line_id=line.pk if line else None,
            )
        return lot

    return _make


@pytest.fixture
def make_damaged(owner) -> Callable[..., DamagedLot]:
    """Move `qty` units of a lot into a damaged lot, counters kept consistent."""

    def _make(lot: StockLot, qty: int = 1) -> DamagedLot:
        with transaction.atomic():
            lock_stock([lot.variant_id])
            StockLot.objects.filter(pk=lot.pk).update(qty_left=F("qty_left") - qty)
            VariantStock.objects.filter(pk=lot.variant_id).update(
                on_hand=F("on_hand") - qty, damaged=F("damaged") + qty
            )
            return DamagedLot.objects.create(
                variant_id=lot.variant_id,
                lot=lot,
                source="stock",
                qty_in=qty,
                qty_left=qty,
                unit_cost=lot.unit_cost,
                cost_includes_vat=lot.cost_includes_vat,
                created_by=owner,
            )

    return _make
