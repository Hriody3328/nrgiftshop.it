"""Fix round 1 (FX2), order screens: an abandoned owner POST replayed after the password (M1),
the `/act/` owner shortcut, retrack guard, history restore, owner activity block."""

# ruff: noqa: F403, F405

import time
from unittest import mock

import pytest

from apps.audit.models import ActivityLog
from apps.fulfilment.models import Shipment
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


def _abandon_then_replay(client, order, action, data, seconds) -> list[str]:
    """POST at the password wall (allauth stores it), walk away, `seconds` later open the same
    page and type the password: allauth replays the stored POST. Returns the final messages."""
    stale(client)
    wall = client.post(owner_url(order, action), data)
    assert wall.status_code == 302 and "reauthenticate" in wall["Location"]
    with mock.patch("time.time", return_value=time.time() + seconds):
        again = client.get(owner_url(order, action))
        assert again.status_code == 302 and "reauthenticate" in again["Location"]
        done = client.post(again["Location"], {"password": PASSWORD}, follow=True)
    return messages_of(done)


def test_owner_confirm_replay_after_15_minutes_writes_nothing(owner_client, pay_now):
    reauth(owner_client)
    data = _form(owner_client, pay_now, "switch-to-c")
    shown = _abandon_then_replay(owner_client, pay_now, "switch-to-c", data, 16 * 60)
    assert TOO_OLD in shown
    assert refresh(pay_now).payment_option == "A"


def test_owner_confirm_replay_within_the_window_is_refused_after_the_newer_password(
    owner_client, pay_now
):
    reauth(owner_client)
    data = _form(owner_client, pay_now, "switch-to-c")
    shown = _abandon_then_replay(owner_client, pay_now, "switch-to-c", data, 10 * 60)
    assert TOO_OLD in shown  # FX3 A: the page predates the password
    assert refresh(pay_now).payment_option == "A"
    assert not ActivityLog.objects.filter(action="order.option_switched").exists()


def test_a_missing_expected_status_is_refused(owner_client, pay_now):
    reauth(owner_client)
    data = _form(owner_client, pay_now, "switch-to-c")
    data.pop("expected_status")
    owner_client.post(owner_url(pay_now, "switch-to-c"), data)
    assert refresh(pay_now).payment_option == "A"


# --- /act/ owner shortcut (L2) -----------------------------------------------------------------
def test_act_shortcut_with_money_that_arrived_goes_to_the_confirm_page(
    owner_client, make_confirmed, monkeypatch
):
    from apps.orders.tests.factories import make_payment
    from apps.portal.orders import views_actions

    order = make_confirmed("express")
    make_payment(order, amount=10)
    # the page was rendered while the order looked unpaid: the redirect check said "no password"
    monkeypatch.setattr(views_actions, "_owner_confirm_redirect", lambda *a, **k: None)
    response = owner_client.post(
        url_of("order_act", order), {"action": "cancel", "reason": "customer asked"}
    )
    assert response.status_code == 303
    assert response["Location"] == owner_url(order, "cancel")
    assert refresh(order).status == "confirmed"


# --- retrack guard -----------------------------------------------------------------------------
def test_retrack_form_carries_the_shipment_and_refuses_another(staff_client, make_confirmed):
    order = make_confirmed("standard")
    staff_client.post(
        url_of("order_act", order),
        {"action": "ship", "carrier": "brt", "tracking_number": "123456789"},
    )
    html = staff_client.get(url_of("order_detail", order)).content.decode()
    shipment = Shipment.objects.get(order=order)
    assert f'name="expected_shipment_id" value="{shipment.pk}"' in html
    staff_client.post(
        url_of("order_act", order),
        {
            "action": "retrack",
            "carrier": "gls",
            "tracking_number": "ABC12345",
            "reason": "typo",
            "expected_shipment_id": str(shipment.pk + 99),
        },
    )
    assert Shipment.objects.get(order=order).carrier_code == "brt"


# --- list history restore ----------------------------------------------------------------------
def test_orders_list_history_restore_returns_the_full_page(owner_client):
    url = url_of("orders")
    partial = owner_client.get(url, headers={"HX-Request": "true"}).content.decode()
    assert "<html" not in partial
    restored = owner_client.get(
        url, headers={"HX-Request": "true", "HX-History-Restore-Request": "true"}
    ).content.decode()
    assert "<html" in restored


# --- owner activity block ----------------------------------------------------------------------
def test_owner_sees_the_activity_staff_does_not(owner_client, staff_client, staff, stocked):
    from apps.orders.services import lifecycle

    order = lifecycle.confirm_c(new_c(stocked), actor=staff)
    detail = url_of("order_detail", order)
    owner_html = owner_client.get(detail).content.decode()
    assert 'id="activity"' in owner_html and "Confirmed" in owner_html
    assert (staff.full_name or staff.username or staff.email) in owner_html  # who confirmed it
    staff_html = staff_client.get(detail).content.decode()
    assert 'id="activity"' not in staff_html and "Activity" not in staff_html
