"""T30: the orders list (access, tabs, filters, search, HTMX partial, per-page pref, query cap)."""

# ruff: noqa: F403

import pytest
from django.urls import reverse

from apps.orders.tests.factories import make_order
from apps.portal.selectors import get_preference

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
LIST = "/portal/orders/"


@pytest.fixture
def fleet(db):
    """New C, Confirmed, Shipped and Ready orders to filter."""
    orders = {
        "new": make_order(number="NR-2000-000001", name="Anna Verdi", payment_option="C"),
        "conf": make_order(
            number="NR-2000-000002", name="Bruno Neri", status="confirmed", phone="+39 333 111 2222"
        ),
        "ship": make_order(number="NR-2000-000003", name="Carla Gialli", status="shipped"),
        "ready": make_order(
            number="NR-2000-000004",
            name="Dino Blu",
            status="ready_for_pickup",
            delivery_method="pickup",
        ),
        "review": make_order(
            number="NR-2000-000005", name="Elena Rossi", status="confirmed", needs_review=True
        ),
    }
    return orders


def numbers(response) -> list[str]:
    return [r["number"] for r in response.context["rows"]]


def test_access(client, owner, staff, customer):
    anon = client.get(LIST)
    assert anon.status_code == 302 and "/accounts/login/" in anon["Location"]
    client.force_login(customer)
    assert client.get(LIST).status_code == 403
    client.force_login(staff)
    assert client.get(LIST).status_code == 200
    client.force_login(owner)
    assert client.get(LIST).status_code == 200


def test_tabs(staff_client, fleet):
    assert set(numbers(staff_client.get(LIST))) == {o.number for o in fleet.values()}
    assert numbers(staff_client.get(LIST + "?tab=new")) == [fleet["new"].number]
    assert set(numbers(staff_client.get(LIST + "?tab=confirmed"))) == {
        fleet["conf"].number,
        fleet["review"].number,
    }
    assert set(numbers(staff_client.get(LIST + "?tab=shipped"))) == {
        fleet["ship"].number,
        fleet["ready"].number,
    }
    # a junk tab falls back to all
    assert len(numbers(staff_client.get(LIST + "?tab=zzz"))) == 5


def test_filters_and_search(staff_client, fleet):
    assert numbers(staff_client.get(LIST + "?f=needs_review")) == [fleet["review"].number]
    assert numbers(staff_client.get(LIST + "?f=ready_pickup")) == [fleet["ready"].number]
    assert numbers(staff_client.get(LIST + "?m=pickup")) == [fleet["ready"].number]
    assert numbers(staff_client.get(LIST + "?q=bruno")) == [fleet["conf"].number]
    assert numbers(staff_client.get(LIST + "?q=3331112222")) == [fleet["conf"].number]
    assert numbers(staff_client.get(LIST + "?q=NR-2000-000003")) == [fleet["ship"].number]
    response = staff_client.get(LIST + "?q=nobody")
    assert numbers(response) == []
    assert "Nothing matches" in response.content.decode()


def test_htmx_partial_and_headers(staff_client, fleet):
    full = staff_client.get(LIST)
    assert 'id="p-list"' in full.content.decode()
    part = staff_client.get(LIST + "?q=anna", HTTP_HX_REQUEST="true")
    html = part.content.decode()
    assert "Anna Verdi" in html and "<html" not in html and "o-form" not in html
    assert "no-store" in full["Cache-Control"]
    assert full["Referrer-Policy"] == "same-origin"
    assert "HX-Request" in full["Vary"]


def test_empty_tab(staff_client):
    assert "No orders here" in staff_client.get(LIST).content.decode()


def test_per_page_pref(staff_client, staff):
    url = reverse("portal:orders_per_page_pref")
    assert staff_client.get(url).status_code == 405
    response = staff_client.post(url, {"per_page": "50", "next": "/portal/orders/?tab=new"})
    assert response.status_code == 303 and response["Location"] == "/portal/orders/?tab=new"
    assert get_preference(staff, "orders.per_page") == "50"
    assert staff_client.post(url, {"per_page": "7"}).status_code == 400
    # an off-site `next` is ignored
    response = staff_client.post(url, {"per_page": "20", "next": "https://evil.example/x"})
    assert response["Location"] == LIST


def test_pager(staff_client):
    for n in range(25):
        make_order(number=f"NR-2000-{n + 100:06d}")
    page1 = staff_client.get(LIST)
    assert len(numbers(page1)) == 20 and page1.context["pager"]["pages"] == 2
    assert len(numbers(staff_client.get(LIST + "?page=2"))) == 5


def test_query_cap(staff_client, django_assert_max_num_queries):
    for n in range(5):
        make_order(number=f"NR-2000-{n + 100:06d}")
    staff_client.get(LIST)
    with django_assert_max_num_queries(10):
        assert staff_client.get(LIST).status_code == 200


def test_query_count_same_for_5_and_50(staff_client, staff):
    from apps.portal import services as portal_services

    portal_services.set_preference(staff, "orders.per_page", "100")
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    def count() -> int:
        with CaptureQueriesContext(connection) as ctx:
            staff_client.get(LIST)
        return len(ctx)

    for n in range(5):
        make_order(number=f"NR-2000-{n + 100:06d}")
    small = count()
    for n in range(45):
        make_order(number=f"NR-2000-{n + 200:06d}")
    assert count() == small
