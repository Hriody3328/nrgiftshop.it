"""The shipped mail extras and the ship check hook."""

import pytest

from apps.fulfilment import hooks
from apps.fulfilment.models import Shipment
from apps.orders.errors import TransitionRefused
from apps.orders.models import OrderEvent
from apps.orders.tests.factories import make_order

pytestmark = pytest.mark.django_db


def _shipment(order, **kw):
    values = {
        "order": order,
        "source": "manual",
        "status": "in_transit",
        "carrier_code": "ups",
        "carrier_name": "UPS",
        "tracking_number": "1Z999AA1",
        "tracking_url": "https://www.ups.com/track?tracknum=1Z999AA1",
    }
    values.update(kw)
    return Shipment.objects.create(**values)


def test_extras_only_for_the_shipped_event():
    order = make_order()
    _shipment(order)
    assert hooks.shipped_extras(order, OrderEvent(order=order, type="confirmed")) == {}
    extras = hooks.shipped_extras(order, OrderEvent(order=order, type="shipped"))
    assert extras == {
        "carrier_name": "UPS",
        "tracking_number": "1Z999AA1",
        "tracking_url": "https://www.ups.com/track?tracknum=1Z999AA1",
    }
    assert all(isinstance(v, str) for v in extras.values())


def test_no_shipment_gives_no_extras():
    order = make_order()
    assert hooks.shipped_extras(order, OrderEvent(order=order, type="shipped")) == {}


def test_voided_shipments_are_ignored():
    from django.utils import timezone

    order = make_order()
    _shipment(order, status="voided", voided_at=timezone.now())
    assert hooks.shipped_extras(order, OrderEvent(order=order, type="shipped")) == {}


def test_ship_check_decides_by_delivery_method():
    standard = make_order(delivery_method="standard")
    with pytest.raises(TransitionRefused):
        hooks.ship_check(standard)
    _shipment(standard)
    hooks.ship_check(standard)
    hooks.ship_check(make_order(delivery_method="express"))
    hooks.ship_check(make_order(delivery_method="pickup"))


def test_a_pending_sendcloud_label_does_not_pass():
    order = make_order(delivery_method="standard")
    Shipment.objects.create(order=order, source="sendcloud", status="label_pending")
    with pytest.raises(TransitionRefused):
        hooks.ship_check(order)
