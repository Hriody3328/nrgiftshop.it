"""Fix round 2 (FX3), order screens: owner confirm replay after a newer password (A), the `/act/`
owner shortcut ignoring a posted `expected_paid` (B), retrack (E), activity actor (F, H)."""

# ruff: noqa: F403, F405

import time

import pytest

from apps.orders.models import Order
from apps.orders.tests.svc import make_customer, place

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
TOO_OLD = "This form is too old. Reopen the page and try again."


def owner_url(order, action):
    return url_of("order_owner_action", order, action=action)


def refresh(order) -> Order:
    return Order.objects.get(pk=order.pk)


@pytest.fixture
def pay_now(stocked):
    buyer = make_customer(verified=True)
    return place((stocked, 1), option="A", delivery="pickup", user=buyer).order


def _form(client, order, action) -> dict:
    key = client.get(owner_url(order, action)).context["form_key"]
    return {
        "reason": "owner says so",
        "form_key": key,
        "expected_status": order.status,
        "expected_paid": "0.00",
    }


# --- A: a form older than the latest password --------------------------------------------------
def test_owner_confirm_form_issued_before_a_newer_password_writes_nothing(owner_client, pay_now):
    reauth(owner_client)
    data = _form(owner_client, pay_now, "switch-to-c")
    time.sleep(0.05)
    reauth(owner_client)
    response = owner_client.post(owner_url(pay_now, "switch-to-c"), data, follow=True)
    assert TOO_OLD in messages_of(response)
    assert refresh(pay_now).payment_option == "A"


def test_owner_confirm_form_issued_after_the_password_acts(owner_client, pay_now):
    reauth(owner_client)
    time.sleep(0.05)
    data = _form(owner_client, pay_now, "switch-to-c")
    owner_client.post(owner_url(pay_now, "switch-to-c"), data)
    assert refresh(pay_now).payment_option == "C"


# --- B: `/act/` owner shortcut ignores a posted expected_paid -----------------------------------
def test_act_shortcut_ignores_a_posted_expected_paid(owner_client, make_confirmed, monkeypatch):
    from apps.orders.tests.factories import make_payment
    from apps.portal.orders import views_actions

    order = make_confirmed("express")
    make_payment(order, amount=10)
    monkeypatch.setattr(views_actions, "_owner_confirm_redirect", lambda *a, **k: None)
    owner_client.post(
        url_of("order_act", order),
        {
            "action": "cancel",
            "reason": "customer asked",
            "expected_paid": "10.00",  # the real figure, posted straight to /act/
            "expected_status": "confirmed",
        },
    )
    assert refresh(order).status == "confirmed"  # the confirm page was not bypassed


# --- E: retrack guard cannot be skipped ----------------------------------------------------------
NOTHING_CHANGED = "Nothing changed: this tracking number is already set."


def _shipped(staff_client, make_confirmed):
    from apps.fulfilment.models import Shipment

    order = make_confirmed("standard")
    staff_client.post(
        url_of("order_act", order),
        {"action": "ship", "carrier": "brt", "tracking_number": "123456789"},
    )
    return order, Shipment.objects.get(order=order)


def _retrack(order, shipment_id=None, **extra):
    data = {
        "action": "retrack",
        "carrier": "gls",
        "tracking_number": "ABC12345",
        "reason": "typo",
        **extra,
    }
    if shipment_id is not None:
        data["expected_shipment_id"] = str(shipment_id)
    return data


def test_retrack_without_the_shipment_id_is_refused(staff_client, make_confirmed):
    from apps.fulfilment.models import Shipment

    order, _first = _shipped(staff_client, make_confirmed)
    staff_client.post(url_of("order_act", order), _retrack(order))
    assert Shipment.objects.get(order=order).carrier_code == "brt"
    assert Shipment.objects.filter(order=order).count() == 1


def test_retrack_double_tap_says_nothing_changed_and_queues_one_mail(staff_client, make_confirmed):
    from apps.notify.models import NotificationOutbox

    order, first = _shipped(staff_client, make_confirmed)
    NotificationOutbox.objects.filter(template="order_tracking").delete()
    data = _retrack(order, first.pk)
    one = staff_client.post(url_of("order_act", order), data, follow=True)
    assert "Tracking number changed. The customer got a new email." in messages_of(one)
    two = staff_client.post(url_of("order_act", order), data, follow=True)
    assert NOTHING_CHANGED in messages_of(two)
    assert "Tracking number changed. The customer got a new email." not in messages_of(two)
    assert NotificationOutbox.objects.filter(template="order_tracking").count() == 1
