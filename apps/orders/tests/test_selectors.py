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


def test_blank_coupon_code_runs_no_facts_loader(variant):
    from apps.orders.pricing_providers import isolated_registry, register_facts_loader

    calls = []
    with isolated_registry(empty=True):
        register_facts_loader("coupon", lambda **kw: calls.append(kw))
        ctx = ctx_for(variant.pk, coupon_code="   ")
    assert calls == [] and ctx.facts == {} and ctx.coupon_code == ""


def test_coupon_code_and_customer_reach_the_loader_and_the_context(variant):
    from apps.orders.pricing import CustomerRef
    from apps.orders.pricing_providers import isolated_registry, register_facts_loader

    ref = CustomerRef(5, ("a@x.test",))
    got = {}

    def loader(*, coupon_code, customer, now):
        got.update(code=coupon_code, customer=customer, now=now)
        return {"hello": 1}

    with isolated_registry(empty=True):
        register_facts_loader("coupon", loader)
        ctx = ctx_for(variant.pk, coupon_code=" ten ", customer=ref)
    assert (
        ctx.facts == {"coupon": {"hello": 1}} and ctx.customer is ref and ctx.coupon_code == "ten"
    )
    assert got == {"code": "ten", "customer": ref, "now": ctx.now}


def test_variant_info_carries_product_and_category_ids(variant):
    info = ctx_for(variant.pk).variants[variant.pk]
    assert info.product_id == variant.product_id
    assert info.category_id == variant.product.category_id


def test_tracking_and_receipt_views_show_the_coupon(variant):
    from apps.orders.customer_selectors import receipt_view
    from apps.orders.selectors import tracking_view
    from apps.orders.tests.factories import make_order

    o = make_order(coupon_discount=Decimal("5.00"), coupon_code="TEN")
    t = tracking_view(o)
    assert (t["subtotal"], t["coupon_code"], t["coupon_discount"], t["shipping_fee"]) == (
        Decimal("50.00"), "TEN", Decimal("5.00"), Decimal("5.90"),
    )  # fmt: skip
    assert receipt_view(o)["coupon_code"] == "TEN"


def test_tracking_lines_carry_the_photo_of_the_variant_or_the_product(variant):
    from apps.catalogue.models import ProductImage
    from apps.orders.selectors import tracking_view
    from apps.orders.tests.factories import make_line, make_order

    o = make_order()
    line = make_line(o, variant)
    assert [ln["thumb"] for ln in tracking_view(o)["lines"]] == [""]  # no photo: an icon is shown
    product_id = line.variant.product_id
    ProductImage.objects.create(product_id=product_id, image="p/a.webp", thumb="p/a-t.webp")
    assert tracking_view(o)["lines"][0]["thumb"].endswith("p/a-t.webp")
    own = ProductImage.objects.create(
        product_id=product_id, image="p/b.webp", thumb="p/b-t.webp", sort=5
    )
    Variant.objects.filter(pk=line.variant_id).update(image=own)
    assert tracking_view(o)["lines"][0]["thumb"].endswith("p/b-t.webp")
