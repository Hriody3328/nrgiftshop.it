"""T35: the owner-only actions (re-auth, replay safety, reason, `/act/` redirects)."""

# ruff: noqa: F403, F405

import re

import pytest
from django.urls import reverse

from apps.accounts.models import CustomerProfile
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.services import lifecycle
from apps.orders.tests.svc import make_customer, place

from .orders_fixtures import *

pytestmark = pytest.mark.django_db


def owner_url(order, action):
    return reverse("portal:order_owner_action", kwargs={"number": order.number, "action": action})


def refresh(order) -> Order:
    return Order.objects.get(pk=order.pk)


@pytest.fixture
def pay_now(stocked):
    """A New A order (switch-to-c candidate); pickup keeps D1 true."""
    buyer = make_customer(verified=True)
    return place((stocked, 1), option="A", delivery="pickup", user=buyer).order


def page_key(client, order, action) -> str:
    return client.get(owner_url(order, action)).context["form_key"]


def post_data(order, key, **extra):
    return {
        "reason": "owner says so",
        "form_key": key,
        "expected_status": order.status,
        "expected_paid": "0.00",
        **extra,
    }


ALL = (
    "switch-to-c",
    "reset-pin",
    "abort-cancel",
    "remove-verified",
    "cancel",
    "approve-cancel",
    "refuse",
)


@pytest.mark.parametrize("action", ALL)
def test_staff_get_403_and_no_password_prompt(staff_client, pay_now, action):
    response = staff_client.get(owner_url(pay_now, action))
    assert response.status_code == 403
    assert staff_client.post(owner_url(pay_now, action), {"reason": "x"}).status_code == 403


def test_anonymous_and_customer(client, customer, pay_now):
    assert client.get(owner_url(pay_now, "reset-pin")).status_code == 302
    client.force_login(customer)
    assert client.get(owner_url(pay_now, "reset-pin")).status_code == 403


def test_a_stale_owner_is_sent_to_the_password_before_the_form(owner_client, pay_now):
    stale(owner_client)
    response = owner_client.get(owner_url(pay_now, "switch-to-c"))
    assert response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]


def test_confirm_page_and_422(owner_client, pay_now):
    reauth(owner_client)
    response = owner_client.get(owner_url(pay_now, "switch-to-c"))
    html = response.content.decode()
    # plan-008 R2, no HTMX on gated forms: a plain page that loads and posts normally (D0011)
    assert response.status_code == 200
    assert re.search(r'<body[^>]*data-shell="portal-plain"', html)
    assert 'hx-boost="true"' not in html
    assert not re.search(r"\bhx-(get|post|put|patch|delete|trigger|target|swap|include)=", html)
    assert response["Referrer-Policy"] == "same-origin" and "no-store" in response["Cache-Control"]
    key = response.context["form_key"]
    bad = owner_client.post(owner_url(pay_now, "switch-to-c"), post_data(pay_now, key, reason=""))
    assert bad.status_code == 422 and "Give a reason" in bad.content.decode()
    assert refresh(pay_now).payment_option == "A"
    # a 422 leaves the page usable: the new page carries a fresh key
    key2 = bad.context["form_key"]
    ok = owner_client.post(owner_url(pay_now, "switch-to-c"), post_data(pay_now, key2))
    assert ok.status_code == 303 and refresh(pay_now).payment_option == "C"


def test_the_key_works_once(owner_client, pay_now):
    reauth(owner_client)
    key = page_key(owner_client, pay_now, "reset-pin")
    data = post_data(pay_now, key, expected_pin_version=str(pay_now.pin_version))
    assert owner_client.post(owner_url(pay_now, "reset-pin"), data).status_code == 303
    assert refresh(pay_now).pin_version == pay_now.pin_version + 1
    again = owner_client.post(owner_url(pay_now, "reset-pin"), data)
    assert again.status_code == 303
    assert refresh(pay_now).pin_version == pay_now.pin_version + 1  # not twice
    assert OrderEvent.objects.filter(order=pay_now, type="pin_reset").count() == 1


def test_a_changed_expected_value_is_refused(owner_client, pay_now):
    reauth(owner_client)
    key = page_key(owner_client, pay_now, "reset-pin")
    data = post_data(pay_now, key, expected_pin_version=str(pay_now.pin_version + 3))
    owner_client.post(owner_url(pay_now, "reset-pin"), data)
    assert refresh(pay_now).pin_version == pay_now.pin_version
    key = page_key(owner_client, pay_now, "switch-to-c")
    owner_client.post(
        owner_url(pay_now, "switch-to-c"), post_data(pay_now, key, expected_status="confirmed")
    )
    assert refresh(pay_now).payment_option == "A"


def test_a_stale_post_is_replayed_after_the_password_and_acts_exactly_once(owner_client, pay_now):
    reauth(owner_client)
    key = page_key(owner_client, pay_now, "reset-pin")
    data = post_data(pay_now, key, expected_pin_version=str(pay_now.pin_version))
    stale(owner_client)
    first = owner_client.post(owner_url(pay_now, "reset-pin"), data)
    assert first.status_code == 302 and "/accounts/reauthenticate/" in first["Location"]
    assert refresh(pay_now).pin_version == pay_now.pin_version  # nothing yet
    done = owner_client.post(first["Location"], {"password": PASSWORD})
    assert done.status_code in (302, 303)
    # FX3 A: the page was shown before this newer password, so the replay is refused
    assert refresh(pay_now).pin_version == pay_now.pin_version
    assert not OrderEvent.objects.filter(order=pay_now, type="pin_reset").exists()
    # a page opened after the password acts, exactly once
    key = page_key(owner_client, pay_now, "reset-pin")
    fresh = post_data(pay_now, key, expected_pin_version=str(pay_now.pin_version))
    owner_client.post(owner_url(pay_now, "reset-pin"), fresh)
    owner_client.post(owner_url(pay_now, "reset-pin"), fresh)
    assert refresh(pay_now).pin_version == pay_now.pin_version + 1
    assert OrderEvent.objects.filter(order=pay_now, type="pin_reset").count() == 1


def test_a_replay_with_changed_values_is_refused(owner_client, pay_now):
    reauth(owner_client)
    key = page_key(owner_client, pay_now, "reset-pin")
    data = post_data(pay_now, key, expected_pin_version=str(pay_now.pin_version + 1))
    stale(owner_client)
    first = owner_client.post(owner_url(pay_now, "reset-pin"), data)
    owner_client.post(first["Location"], {"password": PASSWORD})
    assert refresh(pay_now).pin_version == pay_now.pin_version


def test_switch_to_c_and_remove_verified(owner_client, pay_now):
    reauth(owner_client)
    key = page_key(owner_client, pay_now, "switch-to-c")
    owner_client.post(owner_url(pay_now, "switch-to-c"), post_data(pay_now, key))
    assert refresh(pay_now).payment_option == "C"
    key = page_key(owner_client, pay_now, "remove-verified")
    owner_client.post(owner_url(pay_now, "remove-verified"), post_data(pay_now, key))
    profile = CustomerProfile.objects.get(user_id=pay_now.user_id)
    assert not profile.verified


def test_abort_cancel(owner, owner_client, staff, stocked):
    order = new_c(stocked)
    lifecycle.confirm_c(order.pk, actor=staff)
    order = refresh(order)
    # a paid, Confirmed order cancelled by the owner is left Cancelling
    Payment.objects.create(order=order, kind="payment", method="cash", amount=10)
    lifecycle.start_cancel(order.pk, actor=owner, reason="test")
    assert refresh(order).status == "cancelling"
    reauth(owner_client)
    key = page_key(owner_client, order, "abort-cancel")
    response = owner_client.post(
        owner_url(order, "abort-cancel"),
        post_data(order, key, expected_status="cancelling", expected_paid="10.00"),
    )
    assert response.status_code == 303 and refresh(order).status == "confirmed"


def test_owner_cancel_of_a_paid_order_goes_through_the_confirm_page(owner_client, make_confirmed):
    order = make_confirmed("express")
    Payment.objects.create(order=order, kind="payment", method="cash", amount=10)
    act_url = url_of("order_act", order)
    response = owner_client.post(act_url, {"action": "cancel", "reason": "mistake"})
    assert response.status_code == 303 and response["Location"] == owner_url(order, "cancel")
    assert refresh(order).status == "confirmed"
    reauth(owner_client)
    key = page_key(owner_client, order, "cancel")
    data = post_data(order, key, expected_status="confirmed", expected_paid="10.00")
    assert owner_client.post(owner_url(order, "cancel"), data).status_code == 303
    assert refresh(order).status == "cancelling"


def test_owner_cancel_of_an_unpaid_order_is_direct(owner_client, stocked):
    order = new_c(stocked)
    response = owner_client.post(
        url_of("order_act", order), {"action": "cancel", "reason": "mistake"}
    )
    assert response["Location"].endswith("#cancel") and refresh(order).status == "cancelled"


def test_owner_refuse_with_a_deposit_goes_through_the_confirm_page(owner_client, make_confirmed):
    order = make_confirmed("express")
    Payment.objects.create(order=order, kind="payment", method="cash", amount=10)
    lifecycle.ship(order.pk, actor=make_user_owner(owner_client))
    response = owner_client.post(url_of("order_act", order), {"action": "refuse", "reason": "no"})
    assert response["Location"] == owner_url(order, "refuse")


def make_user_owner(client):
    from apps.accounts.models import User

    return User.objects.get(pk=client.session["_auth_user_id"])


def test_staff_cannot_use_the_owner_actions_through_act(staff_client, pay_now):
    for action in ("switch_to_c", "reset_pin", "abort_cancel", "remove_verified"):
        assert (
            staff_client.post(url_of("order_act", pay_now), {"action": action}).status_code == 400
        )


def test_an_action_that_is_not_possible_now_goes_back(owner_client, stocked):
    order = new_c(stocked)
    reauth(owner_client)
    response = owner_client.get(owner_url(order, "abort-cancel"))
    assert response.status_code == 303 and response["Location"].endswith(f"{order.number}/")
