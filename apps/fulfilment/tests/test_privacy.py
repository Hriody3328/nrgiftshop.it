"""T56: the fulfilment privacy section (blocker, export, erase)."""

import pytest
from django.core.files.storage import storages

from apps.accounts import privacy
from apps.accounts.privacy import Subject
from apps.fulfilment.models import SendcloudWebhookEvent, Shipment
from apps.fulfilment.privacy import FulfilmentSection
from apps.fulfilment.services import labels
from apps.orders.models import Order

pytestmark = pytest.mark.django_db


def subject(*orders: Order) -> Subject:
    return Subject(
        user_id=1,
        emails=frozenset(),
        captured={"order_ids": [o.pk for o in orders]},
    )


@pytest.fixture
def labelled(staff, sendcloud_order):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    labels.label_pdf(shipment.pk)
    shipment.refresh_from_db()
    return shipment


def test_the_section_is_registered_between_orders_and_payments():
    keys = [s.key for s in privacy.sections()]
    assert keys.index("orders") < keys.index("fulfilment") < keys.index("payments")
    assert FulfilmentSection.rank == 15


def test_label_open_blocks_while_the_order_is_not_final(sendcloud_order, labelled):
    section = FulfilmentSection()
    assert section.blockers(subject(sendcloud_order)) == ["label_open"]
    Order.objects.filter(pk=sendcloud_order.pk).update(status="delivered")
    assert section.blockers(subject(sendcloud_order)) == []


def test_a_voided_label_does_not_block(staff, sendcloud_order, labelled):
    labels.void_label(labelled.pk, actor=staff, reason="x")
    assert FulfilmentSection().blockers(subject(sendcloud_order)) == []


def test_other_peoples_labels_do_not_block(make_confirmed, sendcloud_order, labelled):
    other = make_confirmed()
    assert FulfilmentSection().blockers(subject(other)) == []


def test_export_lists_carrier_and_tracking(sendcloud_order, labelled):
    data = FulfilmentSection().export(subject(sendcloud_order))
    assert data == {
        "shipments": [
            {"order": sendcloud_order.number, "carrier": "BRT", "tracking_number": "FAKETRACK123"}
        ]
    }


def test_erase_deletes_the_label_and_blanks_matching_bodies(sendcloud_order, labelled):
    name = labelled.label_file.name
    mine = SendcloudWebhookEvent.objects.create(
        event_key="a" * 64, parcel_id=labelled.sendcloud_parcel_id, raw_body=b'{"x": 1}'
    )
    other = SendcloudWebhookEvent.objects.create(
        event_key="b" * 64, parcel_id=999_999, raw_body=b'{"y": 2}'
    )
    Order.objects.filter(pk=sendcloud_order.pk).update(status="delivered")
    counts = FulfilmentSection().erase(subject(sendcloud_order))
    assert counts == {"label_files": 1, "webhook_bodies": 1}
    labelled.refresh_from_db()
    mine.refresh_from_db()
    other.refresh_from_db()
    assert not labelled.label_file and not storages["private"].exists(name)
    assert mine.raw_body is None and other.raw_body is not None
    assert labelled.tracking_number  # the shipment row itself stays


def test_erase_without_shipments_is_a_noop(make_confirmed):
    assert FulfilmentSection().erase(subject(make_confirmed())) == {
        "label_files": 0,
        "webhook_bodies": 0,
    }


def test_export_includes_voided_shipments(staff, sendcloud_order, labelled):
    labels.void_label(labelled.pk, actor=staff, reason="x")
    data = FulfilmentSection().export(subject(sendcloud_order))
    assert [row["tracking_number"] for row in data["shipments"]] == ["FAKETRACK123"]


def test_erase_reports_a_storage_failure_but_the_purge_only_logs_it(
    sendcloud_order, labelled, monkeypatch
):
    from apps.fulfilment.services import purge

    def broken(self, name):
        raise OSError("disk")

    monkeypatch.setattr("django.core.files.storage.FileSystemStorage.delete", broken)
    with pytest.raises(OSError, match="disk"):
        FulfilmentSection().erase(subject(sendcloud_order))
    labelled.refresh_from_db()
    assert labelled.label_file  # still recorded: nothing was claimed deleted
    Order.objects.filter(pk=labelled.order_id).update(status="delivered")
    assert purge.purge_label_files() == 0  # swallowed and logged


def test_erase_blanks_staff_void_reasons(staff, sendcloud_order, labelled):
    labels.void_label(labelled.pk, actor=staff, reason="customer Mario called, wrong street")
    FulfilmentSection().erase(subject(sendcloud_order))
    assert Shipment.objects.get(pk=labelled.pk).void_reason == ""
