"""build_context reads real settings, methods, CAPs, variants and availability."""

from decimal import Decimal

import pytest

from apps.catalogue.models import Product, Variant
from apps.orders.pricing import QuoteItem, quote
from apps.orders.selectors import build_context
from apps.shop.models import CapKind, CapZone, ShopSettings
from apps.stock.services.adjustments import adjust_stock
from apps.stock.tests.reservation_helpers import hold_stock

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def settings_row(db):
    ShopSettings.objects.get_or_create(pk=1)


@pytest.fixture
def make_lot(owner):
    """Put `qty` units on hand through the real adjustment service."""

    def _make(variant, qty):
        Product.objects.filter(pk=variant.product_id).update(active=True)
        adjust_stock(
            actor=owner,
            variant_id=variant.pk,
            mode="add",
            expected_on_hand=0,
            note="opening stock",
            qty=qty,
            unit_cost=Decimal("5.00"),
        )

    return _make


def ctx_for(*variant_ids, **kw):
    kw.setdefault("delivery_method", "pickup")
    kw.setdefault("cap", "")
    kw.setdefault("payment_option", "A")
    return build_context([QuoteItem(v, 1) for v in variant_ids], **kw)


def test_context_carries_settings_methods_caps_and_variant(variant, make_lot):
    make_lot(variant, 1)
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
    CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")
    ctx = ctx_for(variant.pk, level="registered")
    assert ctx.level == "registered"
    assert {"standard", "express", "pickup"} <= set(ctx.methods)
    assert ctx.settings.express_caps >= {"50100"} and ctx.settings.cod_caps >= {"50100"}
    info = ctx.variants[variant.pk]
    assert info.price == Decimal("25.00") and info.available == 1
    assert (info.variant_active, info.product_active, info.category_active) == (True, True, True)


def test_availability_is_on_hand_minus_reserved(variant, make_lot):
    make_lot(variant, 5)
    hold_stock(variant, 2)
    assert ctx_for(variant.pk).variants[variant.pk].available == 3


def test_unknown_variant_is_absent_and_quote_flags_it(variant):
    ctx = ctx_for(variant.pk)
    q = quote([QuoteItem(variant.pk + 999, 1)], ctx)
    assert q.lines[0].error == "unbuyable"


def test_inactive_category_makes_the_line_unbuyable(variant, make_lot):
    make_lot(variant, 5)
    assert quote([QuoteItem(variant.pk, 1)], ctx_for(variant.pk)).ok
    cat = Variant.objects.get(pk=variant.pk).product.category
    cat.active = False
    cat.save()
    q = quote([QuoteItem(variant.pk, 1)], ctx_for(variant.pk))
    assert q.lines[0].error == "unbuyable" and not q.ok


def test_quote_from_real_context_matches_settings(variant, make_lot):
    make_lot(variant, 5)
    q = quote([QuoteItem(variant.pk, 2)], ctx_for(variant.pk, delivery_method="standard"))
    assert q.subtotal == Decimal("50.00") and q.total == q.subtotal + q.shipping_fee
