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
    # 2 of them are the Online badge (marker + one COUNT)
    with django_assert_max_num_queries(12):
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
    staff_client.get(LIST)  # the first visit also creates the badge's marker
    small = count()
    for n in range(45):
        make_order(number=f"NR-2000-{n + 200:06d}")
    assert count() == small


# --- Orders & sales: the Counter tab, the channel badge, the shared row extras (plan-022 WP6) ----
def sale(n: int, **kw):
    values = {
        "number": f"NR-2000-{n:06d}",
        "channel": "store",
        "email": None,
        "delivery_method": None,
        "payment_option": None,
        "status": "delivered",
        "name": "",
    }
    values.update(kw)
    return make_order(**values)


def test_title_and_menu_label(staff_client):
    html = staff_client.get(LIST).content.decode()
    assert "<title>Orders &amp; sales" in html or "<title>Orders & sales" in html
    assert 'class="p-h1">Orders &amp; sales' in html
    assert "Orders &amp; sales</span></a>" in html  # the side menu / bottom bar label


def test_channel_segments_are_links_and_channel_select_is_gone(staff_client, fleet):
    response = staff_client.get(LIST + "?q=anna")
    html = response.content.decode()
    assert 'id="o-ch"' not in html and 'for="o-ch"' not in html
    segments = {g["key"]: g for g in response.context["segments"]}
    assert segments["all"]["on"] and not segments["store"]["on"]
    assert segments["online"]["url"] == "/portal/orders/?q=anna&ch=online"
    assert segments["store"]["url"] == "/portal/orders/?q=anna&ch=store"
    store = staff_client.get(LIST + "?ch=store&pm=cash&q=x&f=due&tab=new")
    on = [g for g in store.context["segments"] if g["on"]]
    assert [g["key"] for g in on] == ["store"]
    assert 'aria-current="page"' in store.content.decode()
    # leaving Counter drops the payment filter, keeps the search
    assert {g["key"]: g["url"] for g in store.context["segments"]}["all"] == "/portal/orders/?q=x"


def test_counter_tab_lists_only_sales_and_hides_online_filters(staff_client, fleet):
    sale(10, name="Walk Buyer")
    response = staff_client.get(LIST + "?ch=store&tab=new&f=due&m=express")
    assert numbers(response) == ["NR-2000-000010"]
    html = response.content.decode()
    assert response.context["tabs"] == []
    assert 'name="f"' not in html and 'name="m"' not in html and 'name="pm"' in html
    assert 'name="ch" value="store"' in html and 'name="q"' in html
    assert "is-new" not in html.split('class="s-stats')[1].split("</nav>")[0]
    online = staff_client.get(LIST + "?ch=online")
    assert "NR-2000-000010" not in numbers(online) and len(online.context["tabs"]) == 4


def test_counter_cards_are_net_money_and_ignore_pm(staff_client):
    today = sale(20)
    cash = make_payment(today, method="cash", amount=Decimal("30.00"))
    make_payment(today, method="cash", kind="refund", amount=Decimal("5.00"), related_payment=cash)
    card = sale(21)
    paid = make_payment(card, method="card_terminal", reference="T1", amount=Decimal("40.00"))
    rev = make_payment(
        card,
        method="card_terminal",
        reference="T1",
        kind="reversal",
        amount=Decimal("40.00"),
        related_payment=paid,
    )
    make_payment(
        card, method="card_terminal", reference="T1", kind="reinstatement", amount=Decimal("10.00"),
        related_payment=rev,
    )  # fmt: skip
    online = make_order(number="NR-2000-000022")
    make_payment(online, method="cash", amount=Decimal("99.00"))  # not a sale: never counted
    cards = {c["key"]: c for c in staff_client.get(LIST + "?ch=store").context["counter_cards"]}
    assert cards["cash"]["amount"] == Decimal("25.00")
    assert cards["card"]["amount"] == Decimal("10.00")
    assert cards["today"]["amount"] == Decimal("35.00") and cards["today"]["count"] == 2
    assert cards["month"]["amount"] == Decimal("35.00") and cards["month"]["count"] == 2
    # the pm filter narrows the rows, never the cards
    response = staff_client.get(LIST + "?ch=store&pm=cash")
    assert numbers(response) == ["NR-2000-000020"]
    again = {c["key"]: c["amount"] for c in response.context["counter_cards"]}
    assert again["card"] == Decimal("10.00") and again["cash"] == Decimal("25.00")


def test_pm_filter_toggles_and_is_validated(staff_client):
    one = sale(30)
    make_payment(one, method="cash")
    other = sale(31)
    make_payment(other, method="card_terminal", reference="T1")
    cards = {c["key"]: c for c in staff_client.get(LIST + "?ch=store").context["counter_cards"]}
    assert cards["cash"]["url"] == "/portal/orders/?ch=store&pm=cash" and not cards["cash"]["on"]
    assert cards["card"]["url"] == "/portal/orders/?ch=store&pm=card_terminal"
    on = {
        c["key"]: c for c in staff_client.get(LIST + "?ch=store&pm=cash").context["counter_cards"]
    }
    assert on["cash"]["on"] and on["cash"]["url"] == "/portal/orders/?ch=store"
    assert numbers(staff_client.get(LIST + "?ch=store&pm=card_terminal")) == [other.number]
    assert set(numbers(staff_client.get(LIST + "?ch=store&pm=bitcoin"))) == {
        one.number,
        other.number,
    }
    # pm means nothing outside the Counter tab
    assert staff_client.get(LIST + "?pm=cash").context["query"].pm == ""


def test_rows_show_badge_method_and_customer_label(staff_client, customer):
    walk = sale(40)
    make_payment(walk, method="card_terminal", reference="T1")
    typed = sale(41, name="Giulia Typed")
    make_payment(typed, method="bank_transfer", reference="B1")
    linked = sale(42, user=customer)
    make_payment(linked, method="cash")
    online = make_order(number="NR-2000-000043", name="Online Olga")
    response = staff_client.get(LIST)
    rows = {r["number"]: r for r in response.context["rows"]}
    assert rows[walk.number]["name"] == "Walk-in customer" and rows[walk.number]["walk_in"]
    assert rows[walk.number]["pay_method"] == "Card terminal"
    assert rows[typed.number]["name"] == "Giulia Typed" and not rows[typed.number]["walk_in"]
    assert rows[typed.number]["pay_method"] == "Bank transfer"
    assert rows[linked.number]["name"] == (customer.full_name or customer.email)
    assert rows[linked.number]["pay_method"] == "Cash"
    assert rows[online.number]["name"] == "Online Olga" and rows[online.number]["pay_method"] == ""
    html = response.content.decode()
    assert "o-chan is-store" in html and "o-chan is-online" in html
    assert "N/A" not in html


def test_counter_queries_stay_flat(staff_client, staff, customer, django_assert_max_num_queries):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from apps.portal import services as portal_services

    portal_services.set_preference(staff, "orders.per_page", "100")

    def count() -> int:
        with CaptureQueriesContext(connection) as ctx:
            assert staff_client.get(LIST + "?ch=store").status_code == 200
            assert staff_client.get(LIST).status_code == 200
        return len(ctx)

    def add(start: int, n: int) -> None:
        for i in range(n):
            o = sale(start + i, user=customer if i % 2 else None)
            make_payment(o, method="cash")
            make_order(number=f"NR-2000-{start + 500 + i:06d}", user=customer)

    add(100, 5)
    staff_client.get(LIST)  # the first visit also creates the badge's marker
    small = count()
    add(200, 45)
    assert count() == small


def test_query_cap_counter_tab(staff_client, django_assert_max_num_queries):
    for n in range(5):
        make_payment(sale(300 + n), method="cash")
    staff_client.get(LIST + "?ch=store")
    # 2 of them are the Online badge (marker + one COUNT)
    with django_assert_max_num_queries(12):
        assert staff_client.get(LIST + "?ch=store").status_code == 200


def test_home_and_customer_page_rows_use_the_shared_extras(
    staff_client, owner_client, customer, django_assert_max_num_queries
):
    walk = sale(400)
    make_payment(walk, method="cash")
    make_order(number="NR-2000-000401", user=customer)
    from apps.orders.customer_list_selectors import customer_orders

    rows = list(customer_orders(customer.pk))
    assert all(hasattr(o, "pay_method") for o in rows)
    home = staff_client.get("/portal/").content.decode()
    assert "Walk-in customer" in home and "o-chan is-store" in home


def test_manual_confirm_filter_chip_is_in_the_filters_panel(staff_client):
    html = staff_client.get(LIST).content.decode()
    assert 'value="bc_new"' in html and "Waiting for manual confirm" in html
