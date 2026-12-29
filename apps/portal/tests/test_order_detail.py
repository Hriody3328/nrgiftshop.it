"""T31, T37 (sentinel, query budget), T37b: the order detail page for staff and the owner."""

# ruff: noqa: F403, F405

import pytest

from apps.orders import pin
from apps.orders.models import Order
from apps.orders.services import lifecycle
from apps.orders.services.cancel_request import request_cancellation
from apps.orders.tests.factories import make_order, make_payment

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
COST = "7.77"


def detail(order: Order) -> str:
    return url_of("order_detail", order)


def money_href(order: Order) -> str:
    return f'href="{url_of("payments_order", order)}"'


@pytest.fixture
def costed(owner, staff, variant):
    """A delivered order whose frozen line cost is 7.77 (one unit)."""
    stock_up(owner, variant, 10, cost=COST)
    order = confirmed_c(owner, staff, variant, qty=1)
    order = lifecycle.ready(order.pk, actor=staff)
    lifecycle.collect_and_deliver(
        order.pk,
        actor=staff,
        method="cash",
        amount=order.total,
        pin=pin.pin_for(order.pk, order.pin_version),
    )
    return Order.objects.get(pk=order.pk)


def test_access_and_404(client, staff, customer, stocked, owner):
    order = new_c(stocked)
    assert client.get(detail(order)).status_code == 302
    client.force_login(customer)
    assert client.get(detail(order)).status_code == 403
    client.force_login(staff)
    assert client.get(detail(order)).status_code == 200
    assert client.get("/portal/orders/NR-2000-999999/").status_code == 404
    assert client.get("/portal/orders/NR-20-1/").status_code == 404


def test_staff_never_sees_cost_profit_or_the_money_panel(staff_client, owner_client, costed):
    html = staff_client.get(detail(costed)).content.decode()
    assert COST not in html
    assert "Profit" not in html and "Cost" not in html
    assert money_href(costed) not in html
    assert "payments/orders" not in html.replace("collect", "")  # no money-panel route at all
    owner_html = owner_client.get(detail(costed)).content.decode()
    assert COST in owner_html
    assert money_href(costed) in owner_html


def test_headers(staff_client, stocked):
    response = staff_client.get(detail(new_c(stocked)))
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "same-origin"
    html = response.content.decode()
    assert 'name="referrer" content="same-origin"' in html
    assert "<script>" not in html and ' style="' not in html


def test_sections_and_customer_buttons(staff_client, stocked):
    order = (
        confirmed_c_express(None, None, stocked) if False else new_c(stocked, delivery="express")
    )
    Order.objects.filter(pk=order.pk).update(phone="+39 333 1234567", addr_phone="+39 333 1234567")
    html = staff_client.get(detail(order)).content.decode()
    for text in (
        "Products",
        "Payment",
        "Timeline",
        "tel:+393331234567",
        "wa.me/393331234567",
        "maps",
    ):
        assert text in html
    assert "Via Roma 1" in html


def test_store_order_is_read_only(staff_client):
    order = make_order(
        number="NR-2000-000777", channel="store", status="delivered", payment_option=None
    )
    html = staff_client.get(detail(order)).content.decode()
    assert 'name="action"' not in html
    assert "counter sale" in html.lower()


def test_undo_note_shows_on_store_orders_only(staff_client):
    note = "To undo this sale, start a return."
    store = make_order(
        number="NR-2000-000778", channel="store", status="delivered", payment_option=None
    )
    assert note in staff_client.get(detail(store)).content.decode()
    online = make_order(number="NR-2000-000779")
    page = staff_client.get(detail(online)).content.decode()
    assert note not in page and "Online order" in page


def test_customer_card_falls_back_to_the_linked_account(staff_client, customer):
    customer.full_name = ""
    customer.save(update_fields=["full_name"])
    order = make_order(
        number="NR-2000-000780", channel="store", status="delivered", payment_option=None,
        name="", email=None, user=customer,
    )  # fmt: skip
    html = staff_client.get(detail(order)).content.decode()
    card = html[html.index('id="customer"') :]
    assert customer.email in card.split("</section>")[0]
    assert "Walk-in customer" not in card.split("</section>")[0]


def test_new_c_shows_confirm_in_the_sticky_bar(staff_client, stocked):
    order = new_c(stocked)
    html = staff_client.get(detail(order)).content.decode()
    assert 'class="o-sticky"' in html and 'value="confirm"' in html


def test_request_banner_and_q11_warning(staff_client, stocked, staff, owner):
    order = confirmed_c_express(owner, staff, stocked)
    request_cancellation(order_id=order.pk, customer=order.user, reason="please")
    html = staff_client.get(detail(order)).content.decode()
    assert "The customer asked to cancel" in html and "please" in html
    assert 'value="approve_cancel"' in html and 'value="decline_cancel"' in html
    assert "o-sticky-warn" in html  # Q11: Ship is offered while a request is open


def test_remove_verified_is_owner_only(staff_client, owner_client, owner, staff, stocked):
    order = confirmed_c_express(owner, staff, stocked)
    assert order.user.customer_profile.verified
    assert "Remove Verified" not in staff_client.get(detail(order)).content.decode()
    owner_html = owner_client.get(detail(order)).content.decode()
    assert "Remove Verified" in owner_html
    assert "/owner/remove-verified/" in owner_html


def test_overpaid_banner_and_no_staff_money_buttons(
    staff_client, owner_client, owner, staff, stocked
):
    order = confirmed_c_express(owner, staff, stocked)
    make_payment(order, method="cash", amount=order.total + 10)
    html = staff_client.get(detail(order)).content.decode()
    assert "More money than the order costs" in html
    for action in ("pay", "collect", "deliver", "ship"):
        assert f'value="{action}"' not in html
    assert money_href(order) not in html
    assert money_href(order) in owner_client.get(detail(order)).content.decode()


def test_query_budget(staff_client, owner_client, django_assert_max_num_queries, costed):
    staff_client.get(detail(costed))
    owner_client.get(detail(costed))
    with django_assert_max_num_queries(26):
        assert staff_client.get(detail(costed)).status_code == 200
    with django_assert_max_num_queries(26):
        assert owner_client.get(detail(costed)).status_code == 200


def test_owner_detail_does_not_call_owner_order_view(owner_client, costed, monkeypatch):
    from apps.orders import owner_selectors

    def boom(*a, **k):
        raise AssertionError("owner_order_view must not run on the detail page")

    monkeypatch.setattr(owner_selectors, "owner_order_view", boom)
    assert owner_client.get(detail(costed)).status_code == 200


# --- coupon code and the sorry-coupon link (plan-011 D8, D15) -------------------------------------
def test_the_order_shows_its_coupon_code_and_free_shipping(staff_client):
    discounted = make_order(
        coupon_code="NATALE10",
        coupon_discount=D("5.00"),
        subtotal=D("50.00"),
        shipping_fee=D("5.90"),
    )
    sums = staff_client.get(detail(discounted)).content.decode().split('class="o-sum"')[1]
    assert 'Coupon <span class="s-pno">NATALE10</span>' in sums and "-€5.00" in sums
    free = make_order(coupon_code="SPEDIZIONE", coupon_discount=D("0.00"), shipping_fee=D("0.00"))
    sums = staff_client.get(detail(free)).content.decode().split('class="o-sum"')[1]
    assert 'Coupon <span class="s-pno">SPEDIZIONE</span></dt><dd>Free shipping</dd>' in sums
    plain = make_order()
    sums = staff_client.get(detail(plain)).content.decode().split('class="o-sum"')[1]
    assert "Coupon" not in sums.split("</dl>")[0]


def test_sorry_coupon_link_is_owner_only_and_needs_a_customer(owner_client, staff_client):
    order = make_order()
    link = f'href="/portal/coupons/sorry/{order.number}/"'
    assert link in owner_client.get(detail(order)).content.decode()
    assert link not in staff_client.get(detail(order)).content.decode()
    counter = make_order(channel="store", email="", status="delivered", delivery_method=None)
    assert "/portal/coupons/sorry/" not in owner_client.get(detail(counter)).content.decode()
