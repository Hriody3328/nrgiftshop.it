"""plan-022 AC9: the counter sale page takes an optional quick contact; linking stays owner-only."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import pytest
from django.urls import reverse

from apps.orders.models import Order
from apps.orders.tests.svc import make_customer, stock_up
from apps.payments.tests.conftest import (  # noqa: F401  (fixtures shared with the payments tests)
    category,
    customer,
    fake_paypal,
    make_product,
    owner,
    shop_ready,
    staff,
    variant,
    variant2,
)
from apps.portal.tests.test_counter_sale import SALE, english, sale_post  # noqa: F401
from apps.portal.tests.test_money_panel_manual import reauth

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 20)
    return variant


def test_staff_fills_the_contact_and_the_done_page_and_order_show_it(client, staff, stocked):
    client.force_login(staff)
    r = client.post(
        SALE,
        sale_post(
            stocked,
            contact_name="  Anna Verdi ",
            contact_phone="333 111 2222",
            contact_email="Anna@Example.TEST",
        ),
    )
    assert r.status_code == 303
    order = Order.objects.get()
    assert (order.name, order.phone, order.email) == (
        "Anna Verdi",
        "333 111 2222",
        "anna@example.test",
    )
    assert "Anna Verdi" in client.get(r["Location"]).content.decode()
    detail = client.get(reverse("portal:order_detail", kwargs={"number": order.number}))
    assert "Anna Verdi" in detail.content.decode()


def test_no_contact_is_a_walk_in_customer(client, staff, stocked):
    client.force_login(staff)
    r = client.post(SALE, sale_post(stocked))
    order = Order.objects.get()
    assert (order.name, order.phone, order.email) == ("", "", None)
    assert "Walk-in customer" in client.get(r["Location"]).content.decode()
    detail = client.get(reverse("portal:order_detail", kwargs={"number": order.number}))
    assert "Walk-in customer" in detail.content.decode()


def test_a_bad_email_is_422_and_nothing_is_sold_and_the_typed_values_stay(client, staff, stocked):
    client.force_login(staff)
    r = client.post(SALE, sale_post(stocked, contact_name="Anna", contact_email="not-an-email"))
    assert r.status_code == 422
    html = r.content.decode()
    assert "Enter a valid email address." in html and 'value="Anna"' in html
    assert not Order.objects.exists()


def test_the_contact_inputs_are_phone_friendly(client, staff):
    client.force_login(staff)
    html = client.get(SALE).content.decode()
    assert 'type="tel"' in html and 'inputmode="tel"' in html and 'inputmode="email"' in html
    assert "data rights" in html


def test_owner_link_overrides_the_typed_contact_and_stays_gated(client, owner, staff, stocked):
    buyer = make_customer()
    client.force_login(staff)
    r = client.post(
        SALE, sale_post(stocked, customer=str(buyer.pk), contact_email="x@example.test")
    )
    assert r.status_code == 403 and not Order.objects.exists()
    client.force_login(owner)
    reauth(client)
    r = client.post(
        SALE,
        sale_post(stocked, customer=str(buyer.pk), contact_name="Typed", contact_email="bad"),
    )
    assert r.status_code == 303  # the typed values are ignored, even an invalid email
    order = Order.objects.get()
    assert order.user_id == buyer.pk and order.name == "Maria Rossi"
    assert order.email == buyer.email and order.phone == "+39 333 1234567"
