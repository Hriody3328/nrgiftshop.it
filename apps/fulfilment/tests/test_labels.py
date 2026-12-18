"""T51-T53: create_label (two phases), lookup_pending, the PDF, void_label, the ship path."""

from datetime import timedelta

import pytest
from django.core.files.storage import storages
from django.test import override_settings
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.fulfilment.models import Shipment
from apps.fulfilment.selectors import live_shipment
from apps.fulfilment.services import labels, shipping
from apps.notify.models import NotificationOutbox
from apps.orders.errors import PermissionDeniedError, TransitionRefused, ValidationFailed
from apps.orders.models import Order
from integrations.sendcloud import NotConfigured, NotFound, Rejected, Unknown
from integrations.sendcloud.fake import make_parcel

pytestmark = pytest.mark.django_db


def age(shipment: Shipment, minutes: int = 30) -> None:
    """Make the label request old enough for "check again" to settle it."""
    Shipment.objects.filter(pk=shipment.pk).update(
        created_at=timezone.now() - timedelta(minutes=minutes)
    )


def test_create_label_pending_then_created(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script(
        "create_parcel", make_parcel(id=777, tracking_number=" ab 12-34 ", carrier_code="brt")
    )
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert shipment.status == "label_created" and shipment.source == "sendcloud"
    assert shipment.sendcloud_parcel_id == 777 and shipment.tracking_number == "AB12-34"
    assert shipment.carrier_code == "brt" and shipment.carrier_name == "BRT"
    assert shipment.weight_g and shipment.created_by == staff
    request = fake_sendcloud.calls_to("create_parcel")[0].kwargs["request"]
    assert request.external_reference == str(shipment.external_ref)
    assert request.order_number == sendcloud_order.number
    assert request.shipping_option_code == "brt:standard" and request.sender_address_id == 55
    assert request.house_number == "" and request.country == "IT"
    logs = ActivityLog.objects.filter(action__startswith="shipment.label")
    assert {entry.action for entry in logs} == {
        "shipment.label_requested",
        "shipment.label_created",
    }
    assert all("AB12-34" not in str(entry.data) for entry in logs)


def test_default_weight_uses_variant_weight_or_500_per_line(staff, sendcloud_order):
    line = sendcloud_order.lines.get()
    variant = line.variant
    variant.weight_g = 0
    variant.save(update_fields=["weight_g"])
    assert labels.default_weight_g(sendcloud_order) == 500
    variant.weight_g = 120
    variant.save(update_fields=["weight_g"])
    assert labels.default_weight_g(sendcloud_order) == 120 * line.qty
    shipment = labels.create_label(sendcloud_order.pk, actor=staff, weight_g=900)
    assert shipment.weight_g == 900


@pytest.mark.parametrize("weight", [0, -5, 70_001])
def test_bad_weight_is_422(staff, sendcloud_order, weight):
    with pytest.raises(ValidationFailed):
        labels.create_label(sendcloud_order.pk, actor=staff, weight_g=weight)
    assert not Shipment.objects.exists()


def test_rejected_voids_the_pending_shipment(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script(
        "create_parcel",
        Rejected(
            "Mario Rossi Via Segretissima",  # free text must never reach void_reason
            status=400,
            code="invalid",
            field="/to_address/postal_code",
        ),
    )
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert shipment.status == "voided"
    assert shipment.void_reason == (
        "Sendcloud refused the label (HTTP 400 invalid /to_address/postal_code)."
    )
    assert "Rossi" not in shipment.void_reason
    assert shipment.voided_at is not None and shipment.voided_by == staff
    assert live_shipment(sendcloud_order.pk) is None
    # a new label may be made after a rejection
    again = labels.create_label(sendcloud_order.pk, actor=staff)
    assert again.status == "label_created" and again.pk != shipment.pk


def test_unknown_stays_pending_then_lookup_finds_the_label(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert shipment.status == "label_pending" and shipment.sendcloud_parcel_id is None
    fake_sendcloud.script("find_parcels", Unknown("still down"))
    assert labels.lookup_pending(shipment.pk, actor=staff).status == "label_pending"
    age(shipment)
    fake_sendcloud.script(
        "find_parcels",
        [
            make_parcel(
                id=901, tracking_number="TRK-9001", external_reference=str(shipment.external_ref)
            )
        ],
    )
    found = labels.lookup_pending(shipment.pk, actor=staff)
    assert found.status == "label_created" and found.sendcloud_parcel_id == 901
    assert fake_sendcloud.calls_to("find_parcels")[-1].kwargs["external_reference"] == str(
        shipment.external_ref
    )
    with pytest.raises(TransitionRefused):  # no longer pending
        labels.lookup_pending(shipment.pk, actor=staff)


def test_unknown_then_lookup_finds_nothing_voids(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    age(shipment)
    fake_sendcloud.script("find_parcels", [])
    voided = labels.lookup_pending(shipment.pk, actor=staff)
    assert voided.status == "voided"
    assert labels.create_label(sendcloud_order.pk, actor=staff).status == "label_created"


def test_double_tap_is_refused_not_an_integrity_error(staff, sendcloud_order, fake_sendcloud):
    labels.create_label(sendcloud_order.pk, actor=staff)
    with pytest.raises(TransitionRefused):
        labels.create_label(sendcloud_order.pk, actor=staff)
    assert Shipment.objects.filter(order=sendcloud_order).count() == 1
    assert len(fake_sendcloud.calls_to("create_parcel")) == 1


def test_staff_cannot_label_their_own_order(staff, make_confirmed):
    from apps.shop.models import ShippingMethod

    ShippingMethod.objects.filter(code="standard").update(carrier="sendcloud")
    order = make_confirmed(email=staff.email)
    with pytest.raises(PermissionDeniedError):
        labels.create_label(order.pk, actor=staff)
    assert not Shipment.objects.exists()


def test_refusals_when_not_configured_or_wrong_order(staff, sendcloud_order, make_confirmed):
    with override_settings(SENDCLOUD_SENDER_ADDRESS_ID=""), pytest.raises(TransitionRefused):
        labels.create_label(sendcloud_order.pk, actor=staff)
    with override_settings(SENDCLOUD_PUBLIC_KEY=""), pytest.raises(TransitionRefused):
        labels.create_label(sendcloud_order.pk, actor=staff)
    Order.objects.filter(pk=sendcloud_order.pk).update(status="new")
    with pytest.raises(TransitionRefused):
        labels.create_label(sendcloud_order.pk, actor=staff)
    assert not Shipment.objects.exists()


def test_method_carrier_must_be_sendcloud(staff, make_confirmed):
    order = make_confirmed()  # the seeded Standard method has carrier "none"
    with pytest.raises(TransitionRefused):
        labels.create_label(order.pk, actor=staff)


def test_tracking_is_normalised_and_an_unusable_number_is_left_empty(
    staff, sendcloud_order, fake_sendcloud
):
    assert labels.normalise_tracking(" jd 01#4600-0 ") == "JD014600-0"
    assert labels.normalise_tracking("ab") == ""
    assert labels.normalise_tracking("") == ""
    assert labels.normalise_tracking("x" * 41) == ""
    fake_sendcloud.script("create_parcel", make_parcel(tracking_number="!!"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert shipment.status == "label_created" and shipment.tracking_number == ""


def test_pdf_is_downloaded_once_then_read_from_private_storage(
    staff, sendcloud_order, fake_sendcloud
):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    fake_sendcloud.script("label_pdf", b"%PDF-1.4 first")
    assert labels.label_pdf(shipment.pk) == b"%PDF-1.4 first"
    shipment.refresh_from_db()
    name = shipment.label_file.name
    assert name.startswith(f"fulfilment/labels/{shipment.pk}/") and name.endswith(".pdf")
    assert storages["private"].exists(name)
    assert labels.label_pdf(shipment.pk) == b"%PDF-1.4 first"
    assert len(fake_sendcloud.calls_to("label_pdf")) == 1
    # a lost file is downloaded again
    storages["private"].delete(name)
    fake_sendcloud.script("label_pdf", b"%PDF-1.4 second")
    assert labels.label_pdf(shipment.pk) == b"%PDF-1.4 second"
    assert len(fake_sendcloud.calls_to("label_pdf")) == 2


def test_pdf_without_a_label_raises_no_label(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("x"))
    pending = labels.create_label(sendcloud_order.pk, actor=staff)
    with pytest.raises(labels.NoLabel):
        labels.label_pdf(pending.pk)
    with pytest.raises(labels.NoLabel):
        labels.label_pdf(999_999)


def test_void_only_while_confirmed(staff, sendcloud_order, fake_sendcloud):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    with pytest.raises(ValidationFailed):
        labels.void_label(shipment.pk, actor=staff, reason=" ")
    voided = labels.void_label(shipment.pk, actor=staff, reason="wrong size")
    assert voided.status == "voided" and voided.void_reason == "wrong size"
    assert len(fake_sendcloud.calls_to("cancel_parcel")) == 1
    assert live_shipment(sendcloud_order.pk) is None
    # a shipped order's label cannot be voided
    second = labels.create_label(sendcloud_order.pk, actor=staff)
    shipping.ship_order(sendcloud_order.pk, actor=staff)
    with pytest.raises(TransitionRefused):
        labels.void_label(second.pk, actor=staff, reason="late")
    assert len(fake_sendcloud.calls_to("cancel_parcel")) == 1


def test_void_survives_a_not_found_but_not_a_rejection(staff, sendcloud_order, fake_sendcloud):
    from integrations.sendcloud import NotFound

    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    fake_sendcloud.script("cancel_parcel", Rejected("409 already collected"))
    with pytest.raises(TransitionRefused):
        labels.void_label(shipment.pk, actor=staff, reason="x")
    shipment.refresh_from_db()
    assert shipment.status == "label_created"
    fake_sendcloud.script("cancel_parcel", NotFound("gone"))
    assert labels.void_label(shipment.pk, actor=staff, reason="x").status == "voided"


def test_ship_with_a_label_needs_no_manual_tracking(staff, sendcloud_order):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert shipping.ship_order(sendcloud_order.pk, actor=staff).pk == shipment.pk
    sendcloud_order.refresh_from_db()
    assert sendcloud_order.status == "shipped"
    assert Shipment.objects.filter(order=sendcloud_order).count() == 1


def test_ship_with_a_label_the_webhook_already_moved_to_in_transit(staff, sendcloud_order):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    Shipment.objects.filter(pk=shipment.pk).update(status="in_transit")
    shipping.ship_order(sendcloud_order.pk, actor=staff)
    sendcloud_order.refresh_from_db()
    assert sendcloud_order.status == "shipped"


def test_a_pending_label_does_not_satisfy_the_ship_check(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("x"))
    labels.create_label(sendcloud_order.pk, actor=staff)
    with pytest.raises(ValidationFailed):  # still asks for a manual carrier and number
        shipping.ship_order(sendcloud_order.pk, actor=staff)


def test_orphan_labels_of_cancelled_orders_are_voided(staff, sendcloud_order, fake_sendcloud):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert labels.void_orphans() == {"voided": 0, "problem": 0, "failed": 0}
    Order.objects.filter(pk=sendcloud_order.pk).update(status="cancelled")
    fake_sendcloud.script("cancel_parcel", Unknown("down"))
    assert labels.void_orphans() == {"voided": 0, "problem": 0, "failed": 1}
    assert labels.void_orphans() == {"voided": 1, "problem": 0, "failed": 0}
    shipment.refresh_from_db()
    assert shipment.status == "voided" and shipment.voided_by is None


# -- fixes of review round 1 -------------------------------------------------------------------


def test_lookup_too_early_keeps_the_label_pending(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    fake_sendcloud.script("find_parcels", [])
    with pytest.raises(TransitionRefused) as info:
        labels.lookup_pending(shipment.pk, actor=staff)
    assert "has not confirmed this label yet" in str(info.value)
    shipment.refresh_from_db()
    assert shipment.status == "label_pending"
    # a young shipment that IS found settles at once
    fake_sendcloud.script(
        "find_parcels", [make_parcel(id=950, external_reference=str(shipment.external_ref))]
    )
    assert labels.lookup_pending(shipment.pk, actor=staff).status == "label_created"


def test_lookup_keeps_only_our_uncancelled_parcels(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    age(shipment)
    ref = str(shipment.external_ref)
    fake_sendcloud.script(
        "find_parcels",
        [
            make_parcel(id=1, external_reference="someone-else"),
            make_parcel(id=2, external_reference=ref[:-1]),
            make_parcel(id=3, external_reference=ref, status_code="CANCELLED"),
            make_parcel(id=4, external_reference=ref, status_code="ANNOUNCEMENT_FAILED"),
            make_parcel(id=5, external_reference=ref),
        ],
    )
    assert labels.lookup_pending(shipment.pk, actor=staff).sendcloud_parcel_id == 5
    # only unusable ones: nothing found, so the label is voided
    Shipment.objects.filter(pk=shipment.pk).update(status="voided", voided_at=timezone.now())
    second = Shipment.objects.create(
        order=sendcloud_order,
        source="sendcloud",
        status="label_pending",
        created_at=timezone.now() - timedelta(minutes=30),
    )
    fake_sendcloud.script(
        "find_parcels",
        [make_parcel(id=6, external_reference=str(second.external_ref), status_code="CANCELLED")],
    )
    assert labels.lookup_pending(second.pk, actor=staff).status == "voided"


def test_the_shipment_id_is_stored_and_used_for_a_single_cancel(
    staff, sendcloud_order, fake_sendcloud
):
    fake_sendcloud.script("create_parcel", make_parcel(id=611, shipment_id="ship-611"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert shipment.sendcloud_shipment_id == "ship-611"
    labels.void_label(shipment.pk, actor=staff, reason="x")
    call = fake_sendcloud.calls_to("cancel_parcel")[0]
    assert call.kwargs == {"parcel_id": 611, "shipment_id": "ship-611"}


def test_void_accepts_a_problem_label(staff, sendcloud_order, fake_sendcloud):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    Shipment.objects.filter(pk=shipment.pk).update(status="problem")
    assert labels.void_label(shipment.pk, actor=staff, reason="stuck").status == "voided"
    assert live_shipment(sendcloud_order.pk) is None


def test_a_problem_label_does_not_satisfy_the_ship_check(staff, sendcloud_order):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    Shipment.objects.filter(pk=shipment.pk).update(status="problem")
    with pytest.raises((ValidationFailed, TransitionRefused)):
        shipping.ship_order(sendcloud_order.pk, actor=staff)
    with pytest.raises((ValidationFailed, TransitionRefused)):
        shipping.ship_order(
            sendcloud_order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234"
        )
    sendcloud_order.refresh_from_db()
    assert sendcloud_order.status == "confirmed"


def test_shipping_with_a_label_hands_it_over_as_in_transit(staff, sendcloud_order):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    shipping.ship_order(sendcloud_order.pk, actor=staff)
    shipment.refresh_from_db()
    assert shipment.status == "in_transit"


def test_orphan_with_a_refused_cancel_becomes_a_problem_and_leaves_the_queue(
    staff, owner, sendcloud_order, fake_sendcloud
):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    Order.objects.filter(pk=sendcloud_order.pk).update(status="cancelled")
    fake_sendcloud.script("cancel_parcel", Rejected("x", status=409, code="invalid"))
    assert labels.void_orphans() == {"voided": 0, "problem": 1, "failed": 0}
    shipment.refresh_from_db()
    assert shipment.status == "problem" and shipment.voided_at is None
    alerts = NotificationOutbox.objects.count()
    assert alerts >= 1
    assert sendcloud_order.number in str(NotificationOutbox.objects.first().context)
    # the next run does not pick it up again
    assert labels.void_orphans() == {"voided": 0, "problem": 0, "failed": 0}
    assert len(fake_sendcloud.calls_to("cancel_parcel")) == 1
    assert NotificationOutbox.objects.count() == alerts


def test_a_404_on_the_orphan_cancel_still_voids(staff, sendcloud_order, fake_sendcloud):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    Order.objects.filter(pk=sendcloud_order.pk).update(status="cancelled")
    fake_sendcloud.script("cancel_parcel", NotFound("gone"))
    assert labels.void_orphans() == {"voided": 1, "problem": 0, "failed": 0}
    shipment.refresh_from_db()
    assert shipment.status == "voided"


def test_void_racing_with_ship_keeps_the_shipment_as_a_problem(
    staff, owner, sendcloud_order, fake_sendcloud
):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)

    def ship_during_the_call(**kwargs):
        shipping.ship_order(sendcloud_order.pk, actor=staff)  # a second person ships meanwhile

    fake_sendcloud.script("cancel_parcel", ship_during_the_call)
    with pytest.raises(TransitionRefused) as info:
        labels.void_label(shipment.pk, actor=staff, reason="wrong size")
    assert "shipped meanwhile" in str(info.value)
    shipment.refresh_from_db()
    sendcloud_order.refresh_from_db()
    assert sendcloud_order.status == "shipped"
    assert shipment.status == "problem" and shipment.voided_at is None
    assert live_shipment(sendcloud_order.pk) == shipment
    assert NotificationOutbox.objects.count() >= 1


def test_create_label_integrity_error_is_a_refusal(staff, sendcloud_order, monkeypatch):
    labels.create_label(sendcloud_order.pk, actor=staff)
    monkeypatch.setattr(labels, "_live", lambda shipments: None)  # the guard misses the live one
    with pytest.raises(TransitionRefused):
        labels.create_label(sendcloud_order.pk, actor=staff)
    assert Shipment.objects.filter(order=sendcloud_order).count() == 1


def test_pdf_refused_for_a_final_order_or_an_old_shipment(staff, sendcloud_order, fake_sendcloud):
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    assert labels.label_pdf(shipment.pk).startswith(b"%PDF-")
    Order.objects.filter(pk=sendcloud_order.pk).update(
        status="shipped", shipped_at=timezone.now() - timedelta(days=31)
    )
    with pytest.raises(labels.NoLabel):
        labels.label_pdf(shipment.pk)
    Order.objects.filter(pk=sendcloud_order.pk).update(
        status="shipped", shipped_at=timezone.now() - timedelta(days=5)
    )
    assert labels.label_pdf(shipment.pk).startswith(b"%PDF-")
    for status in ("delivered", "cancelled"):
        Order.objects.filter(pk=sendcloud_order.pk).update(status=status)
        with pytest.raises(labels.NoLabel):
            labels.label_pdf(shipment.pk)


def test_lookup_with_sendcloud_off_voids_the_pending_label(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    fake_sendcloud.script("find_parcels", NotConfigured("keys removed"))
    voided = labels.lookup_pending(shipment.pk, actor=staff)  # even a young one
    assert voided.status == "voided"
    assert voided.void_reason == "Sendcloud is off; label abandoned."
    assert live_shipment(sendcloud_order.pk) is None  # manual shipping works again


def test_lookup_with_a_persistent_unknown_keeps_it_pending(staff, sendcloud_order, fake_sendcloud):
    fake_sendcloud.script("create_parcel", Unknown("timeout"))
    shipment = labels.create_label(sendcloud_order.pk, actor=staff)
    age(shipment)
    fake_sendcloud.script("find_parcels", Unknown("down"))
    assert labels.lookup_pending(shipment.pk, actor=staff).status == "label_pending"
