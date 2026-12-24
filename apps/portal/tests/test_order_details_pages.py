"""plan-022 WP5: the order "Edit details" page (access, form, 422, 409, success, link, history)."""

# ruff: noqa: F403, F405

from decimal import Decimal

import pytest

from apps.fulfilment.models import Shipment
from apps.orders.models import Order, OrderDetailChange
from apps.orders.tests.factories import make_order, make_payment

from .orders_fixtures import *

pytestmark = pytest.mark.django_db

BASE = {
    "name": "Maria Rossi",
    "phone": "333 0000000",
    "addr_recipient": "Maria Rossi",
    "addr_street": "Via Roma 1",
    "addr_cap": "50100",
    "addr_city": "Firenze",
    "addr_province": "FI",
    "addr_phone": "333 1111111",
    "addr_notes": "Ring twice",
}


def online(**kw) -> Order:
    return make_order(**{**BASE, **kw})


def edit_url(order: Order) -> str:
    return url_of("order_details", order)


def post_data(order: Order, **changes) -> dict[str, str]:
    stamp = OrderDetailChange.objects.filter(order=order).count()
    return {**BASE, "details_version": str(stamp), **changes}


def test_access_anonymous_customer_staff_owner(client, customer, staff, owner):
    order = online()
    assert client.get(edit_url(order)).status_code == 302
    client.force_login(customer)
    assert client.get(edit_url(order)).status_code == 403
    client.force_login(staff)
    assert client.get(edit_url(order)).status_code == 200
    client.force_login(owner)
    assert client.get(edit_url(order)).status_code == 200
    assert client.get("/portal/orders/NR-2000-999999/details/").status_code == 404


def test_form_shows_the_fields_without_the_email(staff_client):
    order = online()
    html = staff_client.get(edit_url(order)).content.decode()
    for name in BASE:
        assert f'name="{name}"' in html
    assert 'name="email"' not in html
    assert 'name="details_version"' in html
    assert "buyer@example.test" not in html
    assert 'value="Via Roma 1"' in html


def test_success_saves_redirects_and_says_so(staff_client):
    order = online()
    response = staff_client.post(
        edit_url(order), post_data(order, addr_street="Via Dante 2", name="Maria Bianchi")
    )
    assert response.status_code == 303
    assert response["Location"] == url_of("order_detail", order)
    order.refresh_from_db()
    assert order.addr_street == "Via Dante 2" and order.name == "Maria Bianchi"
    page = staff_client.get(response["Location"])
    assert "Details saved." in messages_of(page)


def test_422_field_errors_keep_the_typed_values(staff_client):
    order = online()
    blank = staff_client.post(edit_url(order), post_data(order, name=""))
    assert blank.status_code == 422 and "This field is required." in blank.content.decode()
    response = staff_client.post(edit_url(order), post_data(order, addr_cap="5010"))
    assert response.status_code == 422
    html = response.content.decode()
    assert "Enter the delivery address." in html and 'value="5010"' in html
    order.refresh_from_db()
    assert order.addr_cap == "50100" and order.name == "Maria Rossi"


def test_409_redraws_with_the_fresh_values(staff_client, owner_client):
    order = online()
    stale_post = post_data(order, name="Staff Late")  # version 0
    assert (
        owner_client.post(edit_url(order), post_data(order, name="Owner First")).status_code == 303
    )
    response = staff_client.post(edit_url(order), stale_post)
    assert response.status_code == 409
    html = response.content.decode()
    assert 'value="Owner First"' in html and "Staff Late" not in html
    assert 'name="details_version" value="1"' in html
    order.refresh_from_db()
    assert order.name == "Owner First"


def test_double_tap_with_the_same_values_is_a_success(staff_client):
    order = online()
    data = post_data(order, name="Once Only")
    assert staff_client.post(edit_url(order), data).status_code == 303
    assert staff_client.post(edit_url(order), data).status_code == 303
    assert OrderDetailChange.objects.filter(order=order).count() == 1


def test_store_order_is_refused_with_a_message(staff_client):
    order = make_order(channel="store", email=None, delivery_method=None, payment_option=None)
    response = staff_client.get(edit_url(order))
    assert response.status_code == 303
    assert "can't be changed" in " ".join(messages_of(staff_client.get(response["Location"])))
    assert (
        staff_client.post(edit_url(order), {"name": "X", "details_version": "0"}).status_code == 303
    )


@pytest.mark.parametrize("status", ["shipped", "delivered", "cancelled"])
def test_wrong_status_is_refused(staff_client, status):
    order = online(status=status)
    assert staff_client.get(edit_url(order)).status_code == 303
    response = staff_client.post(edit_url(order), post_data(order, name="Nope"))
    assert response.status_code == 303
    order.refresh_from_db()
    assert order.name == "Maria Rossi"


def test_label_blocks_the_page(staff_client):
    order = online(status="confirmed")
    Shipment.objects.create(order=order, source="sendcloud", status="label_pending")
    assert staff_client.get(edit_url(order)).status_code == 303


def test_paid_order_staff_cannot_see_or_post_the_address(staff_client, owner_client):
    order = online(status="confirmed")
    make_payment(order, amount=Decimal("10.00"))
    html = staff_client.get(edit_url(order)).content.decode()
    assert 'name="addr_street"' not in html and 'name="addr_notes"' in html
    assert "only the owner can change the address" in html
    # a forged address field is ignored by the form, so the posted note still saves
    response = staff_client.post(
        edit_url(order), post_data(order, addr_street="Via Forged 9", addr_notes="Call me")
    )
    assert response.status_code == 303
    order.refresh_from_db()
    assert order.addr_street == "Via Roma 1" and order.addr_notes == "Call me"
    assert 'name="addr_street"' in owner_client.get(edit_url(order)).content.decode()


def test_own_order_is_refused(staff, staff_client):
    order = online(email=staff.email)
    assert staff_client.get(edit_url(order)).status_code == 303


def test_link_is_shown_only_when_editing_is_allowed(staff_client):
    open_order = online()
    link = f'href="{edit_url(open_order)}"'
    assert link in staff_client.get(url_of("order_detail", open_order)).content.decode()
    shipped = online(status="shipped")
    assert (
        f'href="{edit_url(shipped)}"'
        not in staff_client.get(url_of("order_detail", shipped)).content.decode()
    )
    store = make_order(channel="store", email=None, delivery_method=None, payment_option=None)
    assert (
        f'href="{edit_url(store)}"'
        not in staff_client.get(url_of("order_detail", store)).content.decode()
    )


def test_timeline_shows_fields_and_old_to_new(staff_client, owner_client):
    order = online()
    staff_client.post(
        edit_url(order), post_data(order, addr_street="Via Dante 2", addr_cap="50122")
    )
    for client in (staff_client, owner_client):
        html = client.get(url_of("order_detail", order)).content.decode()
        assert "Details edited: Street, CAP" in html
        assert "Via Roma 1" in html and "Via Dante 2" in html and "&rarr;" in html


def test_activity_log_label(owner_client, staff_client):
    order = online()
    staff_client.post(edit_url(order), post_data(order, name="Logged"))
    html = owner_client.get(url_of("activity_log")).content.decode()
    assert "Order details edited" in html
    assert "Logged" not in html


def test_the_form_knows_every_editable_field():
    from apps.orders.models import DETAIL_FIELDS
    from apps.portal.orders.forms_details import _TEXT

    assert set(_TEXT) == set(DETAIL_FIELDS)
