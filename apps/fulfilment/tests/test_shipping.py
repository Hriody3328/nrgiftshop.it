"""T21-T23: ship_order and replace_tracking."""

import threading

import pytest
from django.db import connection
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.fulfilment.models import Shipment
from apps.fulfilment.selectors import live_shipment
from apps.fulfilment.services import shipping
from apps.notify.models import NotificationOutbox
from apps.orders.errors import (
    PermissionDeniedError,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderEvent
from apps.orders.services import lifecycle

pytestmark = pytest.mark.django_db


def test_standard_without_tracking_is_422(staff, make_confirmed):
    order = make_confirmed()
    with pytest.raises(ValidationFailed) as exc:
        shipping.ship_order(order.pk, actor=staff)
    assert "tracking_number" in exc.value.errors and "carrier" in exc.value.errors
    with pytest.raises(ValidationFailed):
        shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="a b")
    order.refresh_from_db()
    assert order.status == "confirmed" and not Shipment.objects.exists()


def test_standard_with_tracking_ships_and_mails_the_link(staff, make_confirmed):
    order = make_confirmed()
    shipment = shipping.ship_order(order.pk, actor=staff, carrier="BRT", tracking_number="ab-1234")
    order.refresh_from_db()
    assert order.status == "shipped"
    assert shipment.tracking_number == "AB-1234" and shipment.status == "in_transit"
    assert shipment.source == "manual" and shipment.created_by == staff
    assert "AB-1234" in shipment.tracking_url
    mail = NotificationOutbox.objects.get(template="order_shipped")
    assert mail.context["tracking_number"] == "AB-1234"
    assert mail.context["carrier_name"] == "BRT"
    assert mail.context["tracking_url"].startswith("https://")
    log = ActivityLog.objects.get(action="shipment.created")
    assert log.data == {"source": "manual", "carrier": "brt"}


def test_express_ships_without_a_shipment(staff, make_confirmed):
    order = make_confirmed("express")
    assert shipping.ship_order(order.pk, actor=staff) is None
    order.refresh_from_db()
    assert order.status == "shipped" and not Shipment.objects.exists()
    mail = NotificationOutbox.objects.get(template="order_shipped")
    assert "tracking_number" not in mail.context


def test_pickup_is_refused(staff, make_confirmed):
    order = make_confirmed("pickup")
    with pytest.raises(TransitionRefused):
        shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    order.refresh_from_db()
    assert order.status == "confirmed" and not Shipment.objects.exists()


def test_double_submit_gives_one_shipment_and_a_clean_refusal(staff, make_confirmed):
    order = make_confirmed()
    shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    with pytest.raises(TransitionRefused):
        shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    assert Shipment.objects.filter(order=order).count() == 1
    assert OrderEvent.objects.filter(order=order, type="shipped").count() == 1


@pytest.mark.django_db(transaction=True)
def test_double_submit_in_two_threads(staff, make_confirmed):
    order = make_confirmed()
    results: list[object] = []

    def run() -> None:
        try:
            results.append(
                shipping.ship_order(
                    order.pk, actor=staff, carrier="gls", tracking_number="ABC-1234"
                )
            )
        except Exception as exc:
            results.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(isinstance(r, Shipment) for r in results) == 1
    assert sum(isinstance(r, TransitionRefused) for r in results) == 1
    assert Shipment.objects.filter(order=order).count() == 1
    assert OrderEvent.objects.filter(order=order, type="shipped").count() == 1


def test_a_refusal_rolls_the_shipment_back(staff, make_confirmed):
    order = make_confirmed()
    Order.objects.filter(pk=order.pk).update(needs_review=True)
    with pytest.raises(TransitionRefused):
        shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    assert not Shipment.objects.exists()
    order.refresh_from_db()
    assert order.status == "confirmed"


def test_own_order_is_refused(staff, make_confirmed):
    order = make_confirmed(email=staff.email)
    with pytest.raises(PermissionDeniedError):
        shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    assert not Shipment.objects.exists()


def test_customer_actor_is_refused(customer, make_confirmed):
    order = make_confirmed()
    with pytest.raises(PermissionDeniedError):
        shipping.ship_order(order.pk, actor=customer, carrier="brt", tracking_number="ABC-1234")


def test_q6_applies_to_every_path_to_shipped(staff, make_confirmed):
    order = make_confirmed()
    with pytest.raises(TransitionRefused):
        lifecycle.ship(order.pk, actor=staff)
    # express and pickup pass the check
    assert lifecycle.ship(make_confirmed("express").pk, actor=staff).status == "shipped"


def test_replace_tracking(staff, make_confirmed):
    order = make_confirmed()
    old = shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    NotificationOutbox.objects.all().delete()
    new, changed = shipping.replace_tracking(
        order.pk,
        actor=staff,
        carrier="gls",
        tracking_number="xyz-9999",
        reason="typo",
        expected_shipment_id=old.pk,
    )
    assert changed
    old.refresh_from_db()
    assert old.status == "voided" and old.voided_by == staff and old.void_reason == "typo"
    assert live_shipment(order.pk) == new and new.tracking_number == "XYZ-9999"
    mail = NotificationOutbox.objects.get(template="order_tracking")
    assert mail.context["tracking_number"] == "XYZ-9999"
    assert mail.dedupe_key == f"order-{order.pk}-tracking-{new.pk}"
    assert NotificationOutbox.objects.count() == 1


def test_replace_tracking_needs_shipped_a_reason_and_a_live_shipment(staff, make_confirmed):
    order = make_confirmed()
    with pytest.raises(TransitionRefused):  # still Confirmed
        shipping.replace_tracking(
            order.pk,
            actor=staff,
            carrier="gls",
            tracking_number="XYZ-9999",
            reason="typo",
            expected_shipment_id=1,
        )
    live = shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    with pytest.raises(ValidationFailed):
        shipping.replace_tracking(
            order.pk,
            actor=staff,
            carrier="gls",
            tracking_number="XYZ-9999",
            reason=" ",
            expected_shipment_id=live.pk,
        )
    express = make_confirmed("express")
    shipping.ship_order(express.pk, actor=staff)
    with pytest.raises(TransitionRefused):  # express has no shipment
        shipping.replace_tracking(
            express.pk,
            actor=staff,
            carrier="gls",
            tracking_number="XYZ-9999",
            reason="x",
            expected_shipment_id=1,
        )


def test_the_same_retrack_twice_makes_one_replacement_and_one_mail(staff, make_confirmed):
    order = make_confirmed()
    first = shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    NotificationOutbox.objects.all().delete()
    args = {"carrier": "gls", "tracking_number": "xyz-9999", "reason": "typo"}
    new, changed = shipping.replace_tracking(
        order.pk, actor=staff, expected_shipment_id=first.pk, **args
    )
    assert changed
    again, changed_again = shipping.replace_tracking(
        order.pk, actor=staff, expected_shipment_id=first.pk, **args
    )  # a double tap
    assert again.pk == new.pk and not changed_again
    assert Shipment.objects.filter(order=order).count() == 2
    assert NotificationOutbox.objects.filter(template="order_tracking").count() == 1


def test_retrack_with_a_shipment_that_is_no_longer_live_is_stale(staff, make_confirmed):
    order = make_confirmed()
    first = shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    shipping.replace_tracking(
        order.pk,
        actor=staff,
        carrier="gls",
        tracking_number="XYZ-9999",
        reason="typo",
        expected_shipment_id=first.pk,
    )
    with pytest.raises(StaleOrder):
        shipping.replace_tracking(
            order.pk,
            actor=staff,
            carrier="dhl",
            tracking_number="QQQ-1111",
            reason="again",
            expected_shipment_id=first.pk,
        )
    assert live_shipment(order.pk).tracking_number == "XYZ-9999"


def test_the_fulfilment_privacy_gap_is_closed_by_the_registered_section():
    from apps.orders import hooks

    assert not any("fulfilment privacy section" in g for g in hooks.fire_go_live_checks())


def test_a_shipped_order_with_no_live_shipment_gets_the_manual_one(staff, make_confirmed):
    order = make_confirmed()
    first = shipping.ship_order(order.pk, actor=staff, carrier="brt", tracking_number="ABC-1234")
    Shipment.objects.filter(pk=first.pk).update(status="voided", voided_at=timezone.now())
    args = {"carrier": "gls", "tracking_number": "xyz-9999", "reason": "carrier cancelled"}
    with pytest.raises(StaleOrder):  # the screen showed a shipment that is gone
        shipping.replace_tracking(order.pk, actor=staff, expected_shipment_id=first.pk, **args)
    new, changed = shipping.replace_tracking(order.pk, actor=staff, expected_shipment_id=0, **args)
    assert changed and live_shipment(order.pk) == new and new.tracking_number == "XYZ-9999"
    assert NotificationOutbox.objects.filter(template="order_tracking").count() == 1
    with pytest.raises(StaleOrder):  # a live one now exists, so 0 is out of date
        shipping.replace_tracking(
            order.pk,
            actor=staff,
            carrier="dhl",
            tracking_number="QQQ-1111",
            reason="again",
            expected_shipment_id=0,
        )
