"""T41: the record-payment lookup: orders with a balance, search, link to the detail `#pay`."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import pytest
from django.urls import reverse

from apps.orders.services import ledger
from apps.orders.tests.svc import confirmed_c, place, stock_up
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

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
URL = "/portal/record-payment/"


@pytest.fixture(autouse=True)
def english(owner, staff):
    for user in (owner, staff):
        user.language = "en"
        user.save(update_fields=["language"])


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 60)
    return variant


def test_roles(client, customer, staff):
    assert client.get(URL).status_code == 302
    client.force_login(customer)
    assert client.get(URL).status_code == 403
    client.force_login(staff)
    assert client.get(URL).status_code == 200


def test_lists_orders_with_a_balance_and_links_to_the_pay_section(client, owner, staff, stocked):
    order = confirmed_c(owner, staff, stocked)  # total 50.00, nothing paid
    client.force_login(staff)
    html = client.get(URL).content.decode()
    assert order.number in html and "Due €50.00" in html
    link = reverse("portal:order_detail", kwargs={"number": order.number}) + "#pay"
    assert f'href="{link}"' in html


def test_paid_and_new_orders_are_not_listed(client, owner, staff, stocked):
    paid = confirmed_c(owner, staff, stocked)
    ledger.record_staff_payment(paid, method="cash", amount=paid.total, actor=staff)
    new_a = place((stocked, 1), option="A").order  # New: nothing to record yet
    client.force_login(staff)
    html = client.get(URL).content.decode()
    assert paid.number not in html and new_a.number not in html
    assert "Nothing to collect" in html


def test_search_by_number_and_name_and_no_result(client, owner, staff, stocked):
    one = confirmed_c(owner, staff, stocked)
    two = confirmed_c(owner, staff, stocked)
    client.force_login(staff)
    html = client.get(URL, {"q": one.number}).content.decode()
    assert one.number in html and two.number not in html
    assert one.number in client.get(URL, {"q": one.name[:4]}).content.decode()
    empty = client.get(URL, {"q": "zzzz-nobody"}).content.decode()
    assert "Nothing matches" in empty


def test_page_is_not_cached_and_query_count_is_small(
    client, owner, staff, stocked, django_assert_max_num_queries
):
    for _ in range(4):
        confirmed_c(owner, staff, stocked)
    client.force_login(staff)
    with django_assert_max_num_queries(8):
        response = client.get(URL)
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "same-origin"
