"""T40: today's deliveries: express orders only, CAP order, buttons from `available_actions`,
inline collect end to end, bulk "Out for delivery" with one transaction per order."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import re
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.fulfilment.services import shipping
from apps.orders.models import Order, OrderStatus, Payment
from apps.orders.services.review import flag_review
from apps.orders.tests.svc import confirmed_c, confirmed_c_express, make_customer, place, stock_up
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
from apps.shop.models import CapKind, CapZone

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
URL = "/portal/deliveries/"


@pytest.fixture(autouse=True)
def english(owner, staff):
    for user in (owner, staff):
        user.language = "en"
        user.save(update_fields=["language"])


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 60)
    return variant


def express_at(owner, staff, stocked, cap: str, street: str, **kw) -> Order:
    """A confirmed pay-later express order at `cap`."""
    for kind in (CapKind.EXPRESS, CapKind.COD):
        CapZone.objects.get_or_create(kind=kind, cap=cap)
    from apps.orders.services import lifecycle

    buyer = make_customer(verified=True)
    placed = place((stocked, 2), option="C", delivery="express", cap=cap, user=buyer, **kw)
    Order.objects.filter(pk=placed.order.pk).update(addr_street=street)
    return lifecycle.confirm_c(placed.order, actor=owner if kw else staff)


def card_of(html: str, order: Order) -> str:
    start = html.index(f'id="o-{order.number}"')
    return html[start : html.index("</li>", start)]


def test_anonymous_and_customer_cannot_open_it(client, customer):
    assert client.get(URL).status_code == 302
    client.force_login(customer)
    assert client.get(URL).status_code == 403
    assert client.post(reverse("portal:deliveries_out"), {"order[]": "x"}).status_code == 403


def test_empty_state(client, staff):
    client.force_login(staff)
    response = client.get(URL)
    assert response.status_code == 200
    assert "No deliveries today" in response.content.decode()


def test_express_only_sorted_by_cap_then_street(client, owner, staff, stocked):
    b = express_at(owner, staff, stocked, "50100", "Via Zeta 1")
    a2 = express_at(owner, staff, stocked, "50050", "Via Beta 9")
    a1 = express_at(owner, staff, stocked, "50050", "Via Alfa 3")
    confirmed_c(owner, staff, stocked)  # a pickup order: not on the route
    client.force_login(staff)
    html = client.get(URL).content.decode()
    order_in_page = re.findall(r'id="o-(NR-\d{4}-\d{6,})"', html)
    assert order_in_page == [a1.number, a2.number, b.number]


def test_confirmed_card_has_no_collect_qr_or_refused(client, owner, staff, stocked):
    order = confirmed_c_express(owner, staff, stocked)
    client.force_login(staff)
    card = card_of(client.get(URL).content.decode(), order)
    assert 'name="order[]"' in card and "To take out" in card
    assert 'value="collect"' not in card and "Show QR" not in card and "Refused" not in card
    assert "Due" in card


def test_shipped_card_has_collect_form_qr_and_refused(client, owner, staff, stocked):
    order = confirmed_c_express(owner, staff, stocked)
    shipping.ship_order(order.pk, actor=staff)
    client.force_login(owner)
    html = client.get(URL).content.decode()
    card = card_of(html, order)
    due = D("50.00") + Order.objects.get(pk=order.pk).shipping_fee
    assert 'value="collect"' in card and 'name="method"' in card and "Show QR" in card
    assert f'name="amount" value="{due:.2f}"' in card
    assert reverse("portal:order_act", kwargs={"number": order.number}) in card
    assert "Refused" in card and "Out for delivery" in card
    assert 'name="order[]"' not in card  # already out
    assert reverse("portal:payments_collect", kwargs={"number": order.number}) in card
    assert "google.com/maps" in card and "tel:" in card and "wa.me/" in card


def test_own_order_hides_the_buttons(client, owner, staff, stocked):
    order = express_at(owner, staff, stocked, "50100", "Via Mia 1", email=staff.email)
    shipping.ship_order(order.pk, actor=owner)
    client.force_login(staff)
    card = card_of(client.get(URL).content.decode(), order)
    assert 'value="collect"' not in card and "Refused" not in card


def test_inline_collect_delivers_the_order_and_returns_to_the_page(client, owner, staff, stocked):
    order = confirmed_c_express(owner, staff, stocked)
    shipping.ship_order(order.pk, actor=staff)
    client.force_login(staff)
    card = card_of(client.get(URL).content.decode(), order)
    amount = re.search(r'name="amount" value="([\d.]+)"', card).group(1)
    response = client.post(
        reverse("portal:order_act", kwargs={"number": order.number}),
        {"action": "collect", "method": "cash", "amount": amount, "next": URL},
    )
    assert response.status_code == 303 and response["Location"] == URL
    assert Order.objects.get(pk=order.pk).status == OrderStatus.DELIVERED
    assert Payment.objects.get(order=order).method == "cash"
    assert order.number not in client.get(URL).content.decode()


def test_route_link_has_at_most_ten_stops(client, owner, staff, stocked):
    orders = [express_at(owner, staff, stocked, "50100", f"Via Prova {i}") for i in range(12)]
    assert len(orders) == 12
    client.force_login(staff)
    html = client.get(URL).content.decode()
    link = re.search(r'href="(https://www\.google\.com/maps/dir/[^"]+)"', html).group(1)
    assert link.count("%7C") == 8  # 9 waypoints separated by 8 bars, plus the destination
    assert "Open route in Maps" in html


def test_bulk_out_is_one_transaction_per_order(client, owner, staff, stocked):
    good = confirmed_c_express(owner, staff, stocked)
    bad = express_at(owner, staff, stocked, "50100", "Via Fermo 2")
    flag_review(bad, "something")  # a flagged order cannot be shipped
    client.force_login(staff)
    response = client.post(
        reverse("portal:deliveries_out"), {"order[]": [good.number, bad.number]}, follow=True
    )
    assert response.redirect_chain[-1][0] == URL
    texts = [str(m) for m in response.context["messages"]]
    assert "1 done, 1 refused." in texts
    assert Order.objects.get(pk=good.pk).status == OrderStatus.SHIPPED
    assert Order.objects.get(pk=bad.pk).status == OrderStatus.CONFIRMED


def test_bulk_out_ignores_non_express_and_needs_a_choice(client, owner, staff, stocked):
    pickup = confirmed_c(owner, staff, stocked)
    client.force_login(staff)
    client.post(reverse("portal:deliveries_out"), {"order[]": [pickup.number]})
    assert Order.objects.get(pk=pickup.pk).status == OrderStatus.CONFIRMED
    response = client.post(reverse("portal:deliveries_out"), {}, follow=True)
    assert "Choose at least one order." in [str(m) for m in response.context["messages"]]


def test_get_on_the_bulk_url_is_405_and_pages_are_not_cached(client, staff):
    client.force_login(staff)
    assert client.get(reverse("portal:deliveries_out")).status_code == 405
    response = client.get(URL)
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "same-origin"


def test_page_query_count_does_not_grow(
    client, owner, staff, stocked, django_assert_max_num_queries
):
    for i in range(6):
        express_at(owner, staff, stocked, "50100", f"Via Conto {i}")
    client.force_login(staff)
    with django_assert_max_num_queries(10):
        assert client.get(URL).status_code == 200
