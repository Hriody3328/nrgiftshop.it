"""T52: retention of label files and webhook bodies; the tick tasks are registered."""

from datetime import timedelta

import pytest
from django.core.files.storage import storages
from django.utils import timezone

from apps.core import tick_registry
from apps.fulfilment.models import SendcloudWebhookEvent
from apps.fulfilment.services import labels, purge
from apps.orders.models import Order

pytestmark = pytest.mark.django_db


@pytest.fixture
def labelled(staff, sendcloud_order, fake_sendcloud):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    labels.label_pdf(shipment.pk)
    shipment.refresh_from_db()
    assert shipment.label_file
    return shipment


def gone(name: str) -> bool:
    return not storages["private"].exists(name)


def test_a_fresh_label_is_kept(labelled):
    assert purge.purge_label_files() == 0
    labelled.refresh_from_db()
    assert labelled.label_file


def test_deleted_30_days_after_shipped_at(labelled):
    name = labelled.label_file.name
    Order.objects.filter(pk=labelled.order_id).update(
        status="shipped", shipped_at=timezone.now() - timedelta(days=29)
    )
    assert purge.purge_label_files() == 0
    Order.objects.filter(pk=labelled.order_id).update(
        shipped_at=timezone.now() - timedelta(days=31)
    )
    assert purge.purge_label_files() == 1
    labelled.refresh_from_db()
    assert not labelled.label_file and gone(name)


@pytest.mark.parametrize("status", ["delivered", "cancelled", "rejected", "expired"])
def test_deleted_once_the_order_is_final(labelled, status):
    name = labelled.label_file.name
    Order.objects.filter(pk=labelled.order_id).update(status=status)
    assert purge.purge_label_files() == 1
    assert gone(name)


def test_a_voided_shipments_file_is_deleted(staff, labelled):
    name = labelled.label_file.name
    labels.void_label(labelled.pk, actor=staff, reason="x")
    assert purge.purge_label_files() == 1 and gone(name)


def test_a_missing_file_does_not_break_the_purge(labelled):
    storages["private"].delete(labelled.label_file.name)
    Order.objects.filter(pk=labelled.order_id).update(status="delivered")
    assert purge.purge_label_files() == 1
    labelled.refresh_from_db()
    assert not labelled.label_file


def test_webhook_bodies_are_blanked_after_90_days():
    old = SendcloudWebhookEvent.objects.create(
        event_key="a" * 64, raw_body=b"{}", received_at=timezone.now() - timedelta(days=91)
    )
    new = SendcloudWebhookEvent.objects.create(
        event_key="b" * 64, raw_body=b"{}", received_at=timezone.now() - timedelta(days=89)
    )
    assert purge.purge_webhook_bodies() == 1
    old.refresh_from_db()
    new.refresh_from_db()
    assert old.raw_body is None and new.raw_body is not None


def test_ticks_are_registered_and_run(labelled):
    assert tick_registry.get_task("fulfilment_purge") is not None
    assert tick_registry.get_task("fulfilment_void_orphans") is not None
    from apps.fulfilment import tasks

    assert tasks.fulfilment_purge() == "files 0, bodies 0"
    assert tasks.fulfilment_void_orphans() == "voided=0, problem=0, failed=0"
