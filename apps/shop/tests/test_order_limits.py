"""plan-005 fields: order limits on Payments, cost_to_shop and carrier on Shipping."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.audit.models import ActivityLog
from apps.shop.errors import PermissionDeniedError, ValidationFailed
from apps.shop.models import ShippingMethod, ShopSettings
from apps.shop.services import settings as svc
from apps.shop.services.shipping import MethodInput, update_shipping

pytestmark = pytest.mark.django_db


def _refused(**kw) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        ShopSettings.objects.filter(pk=1).update(**kw)


def test_defaults(shop):
    row = ShopSettings.objects.get(pk=1)
    assert (row.ab_expiry_minutes, row.c_expiry_hours, row.max_open_unpaid) == (30, 48, 3)
    assert (row.max_line_qty, row.max_order_units) == (10, 30)
    assert row.refused_deposit_default == "keep"
    standard = ShippingMethod.objects.get(code="standard")
    assert (standard.cost_to_shop, standard.carrier) == (Decimal("0.00"), "none")


@pytest.mark.parametrize(
    ("field", "low", "high"),
    [
        ("ab_expiry_minutes", 15, 120),
        ("c_expiry_hours", 1, 168),
        ("max_open_unpaid", 1, 10),
        ("max_line_qty", 1, 99),
        ("max_order_units", 1, 999),
    ],
)
def test_db_check_bounds(shop, field, low, high):
    _refused(**{field: low - 1})
    _refused(**{field: high + 1})
    ShopSettings.objects.filter(pk=1).update(**{field: low})
    ShopSettings.objects.filter(pk=1).update(**{field: high})


def test_db_check_refused_deposit_and_method_columns(shop):
    _refused(refused_deposit_default="burn")
    with pytest.raises(IntegrityError), transaction.atomic():
        ShippingMethod.objects.filter(code="standard").update(cost_to_shop=Decimal("-0.01"))
    with pytest.raises(IntegrityError), transaction.atomic():
        ShippingMethod.objects.filter(code="standard").update(carrier="pigeon")


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("ab_expiry_minutes", 14),
        ("ab_expiry_minutes", 121),
        ("c_expiry_hours", 0),
        ("c_expiry_hours", 169),
        ("max_open_unpaid", 0),
        ("max_line_qty", 100),
        ("max_order_units", 0),
        ("max_order_units", True),
        ("max_line_qty", "5"),
        ("refused_deposit_default", "burn"),
    ],
)
def test_service_refuses_out_of_range(shop, owner, payments_input, field, bad):
    with pytest.raises(ValidationFailed) as err:
        svc.update_payments(
            actor=owner,
            loaded_at=shop.payments_updated_at,
            data=payments_input(**{field: bad}),
        )
    assert field in err.value.errors


def test_service_saves_and_logs_one_row(shop, owner, payments_input):
    saved = svc.update_payments(
        actor=owner,
        loaded_at=shop.payments_updated_at,
        data=payments_input(
            ab_expiry_minutes=60,
            c_expiry_hours=72,
            max_open_unpaid=5,
            max_line_qty=20,
            max_order_units=100,
            refused_deposit_default="refund",
        ),
    )
    assert (saved.ab_expiry_minutes, saved.c_expiry_hours, saved.max_open_unpaid) == (60, 72, 5)
    entries = ActivityLog.objects.filter(action="shop.settings_changed", data__section="payments")
    assert entries.count() == 1
    assert entries.get().data["changes"]["ab_expiry_minutes"] == [30, 60]


def test_unchanged_limits_write_nothing(shop, owner, payments_input):
    svc.update_payments(actor=owner, loaded_at=shop.payments_updated_at, data=payments_input())
    assert not ActivityLog.objects.filter(action="shop.settings_changed").exists()


def test_only_the_owner_may_change_the_limits(shop, staff, payments_input):
    with pytest.raises(PermissionDeniedError):
        svc.update_payments(
            actor=staff,
            loaded_at=shop.payments_updated_at,
            data=payments_input(max_open_unpaid=9),
        )


def _method(**kw) -> MethodInput:
    base = {"name_it": "Standard", "name_en": "", "fee": "5.90", "active": True}
    return MethodInput(**{**base, **kw})


def test_shipping_cost_and_carrier_saved_and_logged(shop, owner):
    update_shipping(
        actor=owner,
        loaded_at=shop.shipping_updated_at,
        free_shipping_threshold="60",
        methods={"standard": _method(cost_to_shop="3.40", carrier="sendcloud")},
        express_caps="",
    )
    standard = ShippingMethod.objects.get(code="standard")
    assert (standard.cost_to_shop, standard.carrier) == (Decimal("3.40"), "sendcloud")
    entry = ActivityLog.objects.get(action="shop.settings_changed", data__section="shipping")
    # V24: the cost is owner-only business data, so the log only says that it changed
    assert entry.data["methods"]["standard"]["cost_to_shop"] == "changed"
    assert entry.data["methods"]["standard"]["carrier"] == ["none", "sendcloud"]
    assert "3.40" not in str(entry.data)


def test_shipping_input_without_cost_keeps_the_stored_value(shop, owner):
    ShippingMethod.objects.filter(code="standard").update(
        cost_to_shop=Decimal("2.00"), carrier="own_staff"
    )
    shop.refresh_from_db()
    update_shipping(
        actor=owner,
        loaded_at=shop.shipping_updated_at,
        free_shipping_threshold="60",
        methods={"standard": _method(fee="6.00")},
        express_caps="",
    )
    standard = ShippingMethod.objects.get(code="standard")
    assert (standard.cost_to_shop, standard.carrier) == (Decimal("2.00"), "own_staff")


@pytest.mark.parametrize(
    ("kw", "key"),
    [
        ({"cost_to_shop": "-1"}, "standard.cost_to_shop"),
        ({"cost_to_shop": "abc"}, "standard.cost_to_shop"),
        ({"carrier": "pigeon"}, "standard.carrier"),
    ],
)
def test_shipping_cost_and_carrier_validation(shop, owner, kw, key):
    with pytest.raises(ValidationFailed) as err:
        update_shipping(
            actor=owner,
            loaded_at=shop.shipping_updated_at,
            free_shipping_threshold="60",
            methods={"standard": _method(**kw)},
            express_caps="",
        )
    assert key in err.value.errors


def test_staff_cannot_save_the_shipping_cost(shop, staff):
    with pytest.raises(PermissionDeniedError):
        update_shipping(
            actor=staff,
            loaded_at=shop.shipping_updated_at,
            free_shipping_threshold="60",
            methods={"standard": _method(cost_to_shop="1.00")},
            express_caps="",
        )
