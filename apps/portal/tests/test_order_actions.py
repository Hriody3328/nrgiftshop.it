"""T32, T33, T34: every staff action through `/act/` (303, message, ActivityLog, OrderEvent),
the own-order 403, CSRF and the method guard."""

# ruff: noqa: F403, F405

import pytest
from django.test import Client

from apps.audit.models import ActivityLog
from apps.fulfilment.models import Shipment
from apps.orders import pin
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.services.cancel_request import request_cancellation
from apps.orders.tests.factories import make_order

from .orders_fixtures import *

pytestmark = pytest.mark.django_db


def act(client, order, action, **fields):
    return client.post(url_of("order_act", order), {"action": action, **fields})


def shown(client, response) -> list[str]:
    assert response.status_code == 303, response.status_code
    return follow_messages(client, response)


def refresh(order) -> Order:
    return Order.objects.get(pk=order.pk)


def events(order, type_) -> int:
    return OrderEvent.objects.filter(order=order, type=type_).count()


# --- confirm / reject -------------------------------------------------------------------------
def test_confirm(staff_client, stocked):
    order = new_c(stocked)
    response = act(staff_client, order, "confirm")
    assert response["Location"].endswith(f"{order.number}/#confirm")
    assert any("confirmed" in m for m in shown(staff_client, response))
    assert refresh(order).status == "confirmed" and events(order, "confirmed") == 1
    assert ActivityLog.objects.filter(object_id=str(order.pk), action="order.confirmed").exists()


def test_reject_needs_a_reason(staff_client, stocked):
    order = new_c(stocked)
    messages = shown(staff_client, act(staff_client, order, "reject", reason=""))
    assert refresh(order).status == "new" and messages
    assert shown(staff_client, act(staff_client, order, "reject", reason="no stock for it"))
    assert refresh(order).status == "rejected"


# --- ship / ready / deliver -------------------------------------------------------------------
def test_ship_express(staff_client, make_confirmed):
    order = make_confirmed("express")
    shown(staff_client, act(staff_client, order, "ship"))
    assert refresh(order).status == "shipped" and not Shipment.objects.filter(order=order).exists()


def test_ship_standard_needs_carrier_and_tracking(staff_client, make_confirmed):
    order = make_confirmed("standard")
    msgs = shown(staff_client, act(staff_client, order, "ship", carrier="", tracking_number=""))
    assert refresh(order).status == "confirmed" and len(msgs) == 2
    shown(
        staff_client, act(staff_client, order, "ship", carrier="brt", tracking_number="123456789")
    )
    shipment = Shipment.objects.get(order=order)
    assert refresh(order).status == "shipped" and shipment.tracking_number == "123456789"
    assert events(order, "shipped") == 1


def test_retrack(staff_client, make_confirmed):
    order = make_confirmed("standard")
    act(staff_client, order, "ship", carrier="brt", tracking_number="123456789")
    shipment = Shipment.objects.get(order=order)
    shown(
        staff_client,
        act(
            staff_client,
            order,
            "retrack",
            carrier="gls",
            tracking_number="ABC12345",
            reason="typo",
            expected_shipment_id=str(shipment.pk),
        ),
    )
    assert (
        Shipment.objects.get(order=order, status__in=["in_transit", "created"]).carrier_code
        == "gls"
    )
    assert events(order, "tracking_replaced") == 1


def test_pickup_ready_and_pin(staff_client, make_confirmed):
    order = make_confirmed("pickup")
    shown(staff_client, act(staff_client, order, "ready"))
    assert refresh(order).status == "ready_for_pickup"
    # balance > 0: Deliver is not offered, Collect needs the exact amount and the PIN
    good = pin.pin_for(order.pk, order.pin_version)
    amount = str(order.total)
    wrong = shown(
        staff_client,
        act(staff_client, order, "collect", method="cash", amount=amount, pin="000000"),
    )
    assert refresh(order).pin_failures == 1 and wrong
    assert refresh(order).status == "ready_for_pickup"
    shown(staff_client, act(staff_client, order, "collect", method="cash", amount=amount, pin=good))
    assert refresh(order).status == "delivered"
    assert Payment.objects.get(order=order).method == "cash"


def test_collect_refuses_a_tampered_amount(staff_client, make_confirmed):
    order = make_confirmed("express")
    act(staff_client, order, "ship")
    msgs = shown(staff_client, act(staff_client, order, "collect", method="cash", amount="1.00"))
    assert any("exactly" in m for m in msgs)
    assert refresh(order).status == "shipped" and not Payment.objects.filter(order=order).exists()
    msgs = shown(
        staff_client, act(staff_client, order, "collect", method="paypal", amount=str(order.total))
    )
    assert not Payment.objects.filter(order=order).exists()


def test_deliver_after_payment(staff_client, make_confirmed):
    order = make_confirmed("express")
    act(staff_client, order, "ship")
    act(staff_client, order, "collect", method="cash", amount=str(order.total))
    assert refresh(order).status == "delivered"


# --- pay ---------------------------------------------------------------------------------------
def test_pay_needs_expected_balance(staff_client, make_confirmed):
    order = make_confirmed("express")
    assert act(staff_client, order, "pay", method="cash", amount="5.00").status_code == 400
    assert (
        act(
            staff_client, order, "pay", method="cash", amount="5.00", expected_balance="x"
        ).status_code
        == 400
    )
    assert not Payment.objects.filter(order=order).exists()


def test_pay_records_once_and_a_stale_page_is_refused(staff_client, make_confirmed):
    order = make_confirmed("express")
    fields = {"method": "cash", "amount": "5.00", "expected_balance": str(order.total)}
    shown(staff_client, act(staff_client, order, "pay", **fields))
    assert Payment.objects.filter(order=order).count() == 1
    msgs = shown(staff_client, act(staff_client, order, "pay", **fields))  # the same old form
    assert any("changed since you opened" in m for m in msgs)
    assert Payment.objects.filter(order=order).count() == 1


# --- refuse ------------------------------------------------------------------------------------
def test_refuse_delivery(staff_client, make_confirmed):
    order = make_confirmed("express")
    act(staff_client, order, "ship")
    shown(staff_client, act(staff_client, order, "refuse", reason="not at home"))
    assert refresh(order).status == "delivery_refused"


# --- cancel ------------------------------------------------------------------------------------
def test_staff_cancel_unpaid(staff_client, stocked):
    order = new_c(stocked)
    shown(staff_client, act(staff_client, order, "cancel", reason="customer called"))
    assert refresh(order).status == "cancelled"


def test_staff_cannot_cancel_a_paid_order(staff_client, make_confirmed):
    order = make_confirmed("express")
    Payment.objects.create(order=order, kind="payment", method="cash", amount=10)
    msgs = shown(staff_client, act(staff_client, order, "cancel", reason="x y z"))
    assert refresh(order).status == "confirmed" and msgs


def test_approve_and_decline_a_request(staff_client, make_confirmed, stocked):
    first = make_confirmed("express")
    request_cancellation(order_id=first.pk, customer=first.user, reason="private text")
    shown(staff_client, act(staff_client, first, "approve_cancel", note="called her"))
    assert refresh(first).status == "cancelled"
    assert "private text" not in " ".join(
        OrderEvent.objects.filter(order=first).values_list("reason", flat=True)
    )
    second = new_c(stocked)
    request_cancellation(order_id=second.pk, customer=second.user)
    shown(staff_client, act(staff_client, second, "decline_cancel", reason="already packed"))
    assert refresh(second).status == "new" and refresh(second).cancel_request_outcome == "declined"
    assert events(second, "cancel_request_declined") == 1


# --- guards ------------------------------------------------------------------------------------
def test_unknown_action_is_400_and_get_is_405(staff_client, stocked):
    order = new_c(stocked)
    for bad in ("", "explode", "reset_pin", "switch_to_c", "abort_cancel", "remove_verified"):
        assert act(staff_client, order, bad).status_code == 400
    assert staff_client.get(url_of("order_act", order)).status_code == 405


def test_unknown_order_is_404(staff_client):
    assert (
        staff_client.post("/portal/orders/NR-2000-999999/act/", {"action": "confirm"}).status_code
        == 404
    )


def test_next_is_same_site_only(staff_client, stocked):
    order = new_c(stocked)
    response = act(staff_client, order, "confirm", next="https://evil.example/")
    assert response["Location"].endswith("#confirm")
    other = new_c(stocked)
    response = act(staff_client, other, "confirm", next="/portal/deliveries/")
    assert response["Location"] == "/portal/deliveries/"


def test_roles(client, customer, stocked):
    order = new_c(stocked)
    assert client.post(url_of("order_act", order), {"action": "confirm"}).status_code == 302
    client.force_login(customer)
    assert act(client, order, "confirm").status_code == 403


def test_own_order_is_403(owner, staff, stocked, variant):
    order = make_order(
        number="NR-2000-000900", status="new", payment_option="C", user=staff, email=staff.email
    )
    client = Client()
    client.force_login(staff)
    assert act(client, order, "confirm").status_code == 403
    assert refresh(order).status == "new"


def test_csrf_is_enforced(staff, stocked):
    order = new_c(stocked)
    client = Client(enforce_csrf_checks=True)
    client.force_login(staff)
    response = client.post(url_of("order_act", order), {"action": "confirm"})
    assert response.status_code == 403 and refresh(order).status == "new"
