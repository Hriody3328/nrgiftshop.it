"""T30: the orders list (access, tabs, cards and their amounts, filters, search, HTMX partial,
per-page pref, query cap)."""

# ruff: noqa: F403

from decimal import Decimal

import pytest
from django.urls import reverse

from apps.orders import portal_selectors as ps
from apps.orders.tests.factories import make_order, make_payment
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


def card_counts(response) -> dict[str, int | None]:
    return {t["key"]: t["count"] for t in response.context["tabs"]}


def test_tab_counts_match_the_tabs(staff_client, fleet):
    """The status cards count what each tab lists, for the same search and filters."""
    assert card_counts(staff_client.get(LIST)) == {"all": 5, "new": 1, "confirmed": 2, "shipped": 2}
    # the open tab does not change the cards; the search and the filters narrow all of them
    assert card_counts(staff_client.get(LIST + "?tab=new&q=bruno")) == {
        "all": 1,
        "new": 0,
        "confirmed": 1,
        "shipped": 0,
    }
    assert card_counts(staff_client.get(LIST + "?f=needs_review")) == {
        "all": 1,
        "new": 0,
        "confirmed": 1,
        "shipped": 0,
    }
    html = staff_client.get(LIST + "?tab=shipped").content.decode()
    assert 'class="s-stat is-shipped on"' in html and 'class="s-stat is-new"' in html
    # the live search's partial has only the rows: no count query
    part = staff_client.get(LIST + "?q=anna", HTTP_HX_REQUEST="true")
    assert set(card_counts(part).values()) == {None}


def card_amounts(response) -> dict[str, Decimal | None]:
    return {t["key"]: t["amount"] for t in response.context["tabs"]}


def test_cards_show_the_value_of_each_tab(staff_client, fleet):
    """Every portal user sees each card's value (Σ total); the All value leaves out the orders that
    are no sale; the search narrows the values with the counts; the partial has no cards."""
    make_order(number="NR-2000-000006", status="cancelled", subtotal=Decimal("100.00"))
    make_order(number="NR-2000-000007", status="rejected", subtotal=Decimal("100.00"))
    each = Decimal("55.90")  # make_order: 50.00 + 5.90 shipping
    response = staff_client.get(LIST)
    assert card_counts(response) == {"all": 7, "new": 1, "confirmed": 2, "shipped": 2}
    assert card_amounts(response) == {
        "all": 5 * each,  # the cancelled and the rejected order are not counted
        "new": each,
        "confirmed": 2 * each,
        "shipped": 2 * each,
    }
    html = response.content.decode()
    assert '<span class="s-stat-sub">€111.80</span>' in html  # Confirmed / Shipped
    assert card_amounts(staff_client.get(LIST + "?q=bruno")) == {
        "all": each,
        "new": Decimal("0.00"),
        "confirmed": each,
        "shipped": Decimal("0.00"),
    }
    part = staff_client.get(LIST + "?q=anna", HTTP_HX_REQUEST="true")
    assert set(card_amounts(part).values()) == {None} and part.context["collect"] is None


def test_to_collect_matches_the_due_filter(staff_client, owner_client, fleet):
    """The To collect card holds what the "Payment due" filter lists: Confirmed / Shipped / Ready
    orders with money still owed (a part payment lowers it, a paid order and a New one are not
    in it), for the same search and filters."""
    make_payment(fleet["conf"], amount=Decimal("20.00"))  # 35.90 still owed
    make_payment(fleet["ship"], amount=Decimal("55.90"))  # paid
    response = staff_client.get(LIST)
    collect = response.context["collect"]
    due = ps.order_list(filters=["due"])  # `balance_due` is annotated
    assert collect["count"] == due.count() == 3  # conf, ready, review
    assert collect["amount"] == sum(o.balance_due for o in due) == Decimal("147.70")
    assert collect["on"] is False
    assert collect["url"] == "/portal/orders/?f=due"
    html = response.content.decode()
    assert 'class="s-stats o-stats has-value"' in html
    assert "€147.70" in html and "3 orders" in html
    # the search narrows it; the card is the same for the owner
    narrowed = staff_client.get(LIST + "?q=bruno").context["collect"]
    assert (narrowed["count"], narrowed["amount"]) == (1, Decimal("35.90"))
    assert owner_client.get(LIST).context["collect"]["amount"] == Decimal("147.70")


def test_to_collect_card_turns_the_due_filter_on_and_off(staff_client, fleet):
    # off: the tap opens the All tab with the filter on (due orders are not New)
    off = staff_client.get(LIST + "?tab=new&f=needs_review&q=elena").context["collect"]
    assert off["url"] == "/portal/orders/?q=elena&f=needs_review&f=due"
    # on: the card is marked, and the tap takes the filter off again (keeping the rest)
    response = staff_client.get(LIST + "?f=due&f=needs_review")
    on = response.context["collect"]
    assert on["on"] is True and on["url"] == "/portal/orders/?f=needs_review"
    assert 'class="s-stat is-value o-collect on"' in response.content.decode()
    assert numbers(response) == [fleet["review"].number]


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
    # phones: the scroll window appends "&page=N" to its base URL, so the base always has a "?"
    assert 'data-scroll-window data-url="/portal/orders/?"' in page1.content.decode()
    tab = staff_client.get(LIST + "?tab=new").context["pager"]["page_url"]
    assert tab == "/portal/orders/?tab=new"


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
