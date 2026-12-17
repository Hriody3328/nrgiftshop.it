"""T20: Shipment constraints."""

import pytest
from django.db import IntegrityError, transaction

from apps.fulfilment.models import Shipment
from apps.orders.tests.factories import make_order

pytestmark = pytest.mark.django_db


def _manual(order, **kw):
    values = {
        "order": order,
        "source": "manual",
        "status": "in_transit",
        "carrier_code": "brt",
        "carrier_name": "BRT",
        "tracking_number": "ABC-1234",
    }
    values.update(kw)
    return Shipment.objects.create(**values)


def _refused(**kw):
    order = kw.pop("order", None) or make_order()
    with pytest.raises(IntegrityError), transaction.atomic():
        _manual(order, **kw)


def test_a_valid_manual_shipment():
    assert _manual(make_order()).pk


def test_one_live_shipment_per_order_but_voided_ones_stay():
    order = make_order()
    first = _manual(order)
    with pytest.raises(IntegrityError), transaction.atomic():
        _manual(order, tracking_number="ZZZZ-1")
    from django.utils import timezone

    Shipment.objects.filter(pk=first.pk).update(status="voided", voided_at=timezone.now())
    second = _manual(order, tracking_number="ZZZZ-1")
    assert second.pk and Shipment.objects.filter(order=order).count() == 2


def test_manual_needs_a_tracking_number_and_no_parcel():
    _refused(tracking_number="")
    _refused(sendcloud_parcel_id=5)


def test_sendcloud_needs_a_parcel_once_past_pending():
    order = make_order()
    with pytest.raises(IntegrityError), transaction.atomic():
        Shipment.objects.create(order=order, source="sendcloud", status="label_created")
    ok = Shipment.objects.create(order=order, source="sendcloud", status="label_pending")
    assert ok.pk


def test_voided_status_and_timestamp_go_together():
    _refused(status="voided")  # no voided_at
    _refused(voided_at="2026-01-01T00:00:00Z")  # live with a voided_at


def test_tracking_format_and_https_link():
    _refused(tracking_number="ab-1234")  # lower case
    _refused(tracking_number="AB 1234")
    _refused(tracking_number="ABC")  # too short
    _refused(tracking_url="http://example.test/x")
    assert _manual(make_order(), tracking_url="https://example.test/x").pk
