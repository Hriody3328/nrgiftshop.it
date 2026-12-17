"""T42: the counter sale pages: find, live quote, the sale POST (cash / card / bank, short stock,
price drift, double submit, linked customer, coupon-free form) and the done page."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import re
from decimal import Decimal
from uuid import uuid4

import pytest
from django.urls import reverse

from apps.accounts.models import CustomerProfile
from apps.orders.models import Order, OrderStatus, Payment
from apps.orders.tests.svc import confirmed_c, make_customer, stock_up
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
from apps.portal.tests.test_money_panel_manual import reauth
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
SALE = "/portal/counter-sale/"
QUOTE = "/portal/counter-sale/quote/"


@pytest.fixture(autouse=True)
def english(owner, staff):
    for user in (owner, staff):
        user.language = "en"
        user.save(update_fields=["language"])


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 5)
    return variant


def sale_post(variant, qty=2, **extra):
    data = {
        "sale_key": str(uuid4()),
        "variant[]": [str(variant.pk)],
        "qty[]": [str(qty)],
        "expected_total": f"{D('25.00') * qty:.2f}",
        "method": "cash",
        "reference": "",
    }
    data.update(extra)
    return data


def test_roles(client, customer, staff):
    for url in (SALE, "/portal/counter-sale/find/"):
        assert client.get(url).status_code == 302
    client.force_login(customer)
    assert client.get(SALE).status_code == 403
    assert client.post(QUOTE, {}).status_code == 403
    client.force_login(staff)
    assert client.get(SALE).status_code == 200


def test_page_has_a_key_a_method_select_and_no_coupon_field(client, staff):
    client.force_login(staff)
    response = client.get(SALE)
    html = response.content.decode()
    assert re.search(r'name="sale_key" value="[0-9a-f-]{36}"', html)
    assert 'value="cash"' in html and 'value="card_terminal"' in html
    assert 'value="bank_transfer"' in html and "paypal" not in html.lower()
    assert "coupon" not in html.lower()
    assert "Customer (optional)" not in html  # staff cannot link a customer
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "same-origin"


def test_find_lists_sellable_variants(client, staff, stocked):
    client.force_login(staff)
    html = client.get("/portal/counter-sale/find/", {"q": "Rosa"}).content.decode()
    assert "Rosa" in html and "€25.00" in html and "5 in stock" in html
    assert (
        "No product matches."
        in client.get("/portal/counter-sale/find/", {"q": "zzzz"}).content.decode()
    )


def test_quote_add_step_remove_and_total(client, staff, stocked):
    client.force_login(staff)
    r = client.post(QUOTE, {"op": "add", "v": str(stocked.pk)})
    assert r.status_code == 200 and "€25.00" in r.content.decode()
    assert 'hx-swap-oob="true"' in r.content.decode()
    r = client.post(
        QUOTE, {"variant[]": [stocked.pk], "qty[]": ["1"], "op": "inc", "v": stocked.pk}
    )
    assert 'value="2"' in r.content.decode() and "€50.00" in r.content.decode()
    r = client.post(
        QUOTE, {"variant[]": [stocked.pk], "qty[]": ["2"], "op": "dec", "v": stocked.pk}
    )
    assert 'name="qty[]" value="1"' in r.content.decode()
    r = client.post(QUOTE, {"variant[]": [stocked.pk], "qty[]": ["1"], "op": "rm", "v": stocked.pk})
    assert r.status_code == 200 and "The ticket is empty" in r.content.decode()


def test_quote_with_an_unsellable_line_is_422_with_the_reason(client, staff):
    client.force_login(staff)
    r = client.post(QUOTE, {"variant[]": ["999999"], "qty[]": ["1"]})
    assert r.status_code == 422 and "This item cannot be sold." in r.content.decode()
    assert client.post(QUOTE, {"variant[]": ["x"], "qty[]": ["1"]}).status_code == 422


def test_cash_sale_creates_a_delivered_store_order_and_shows_the_done_page(client, staff, stocked):
    client.force_login(staff)
    response = client.post(SALE, sale_post(stocked, 2))
    order = Order.objects.get()
    assert response.status_code == 303
    assert response["Location"] == reverse("portal:counter_done", kwargs={"number": order.number})
    assert order.channel == "store" and order.status == OrderStatus.DELIVERED
    assert order.total == D("50.00")
    payment = Payment.objects.get(order=order)
    assert payment.method == "cash" and payment.amount == D("50.00")
    assert VariantStock.objects.get(variant=stocked).on_hand == 3
    done = client.get(response["Location"])
    html = done.content.decode()
    assert order.number in html and "€50.00" in html and "New sale" in html
    assert reverse("portal:order_receipt", kwargs={"number": order.number}) in html
    assert "no-store" in done["Cache-Control"]


def test_card_sale_needs_a_reference_and_paypal_is_not_a_method(client, staff, stocked):
    client.force_login(staff)
    r = client.post(SALE, sale_post(stocked, method="card_terminal"))
    assert r.status_code == 422 and "A reference is required for this method." in r.content.decode()
    r = client.post(SALE, sale_post(stocked, method="paypal"))
    assert r.status_code == 422
    assert not Order.objects.exists() and not Payment.objects.exists()
    ok = client.post(SALE, sale_post(stocked, method="bank_transfer", reference="CRO123"))
    assert ok.status_code == 303 and Payment.objects.get().method == "bank_transfer"


def test_short_stock_is_409_with_a_message_and_records_nothing(client, staff, stocked):
    client.force_login(staff)
    r = client.post(SALE, sale_post(stocked, 6))
    assert r.status_code == 409
    assert "Not enough stock: only 5 left of Rosa." in r.content.decode()
    assert not Order.objects.exists()
    assert VariantStock.objects.get(variant=stocked).on_hand == 5
    assert 'name="qty[]" value="6"' in r.content.decode()  # the ticket is kept


def test_price_change_is_409_with_the_new_quote_and_records_nothing(client, staff, stocked):
    client.force_login(staff)
    r = client.post(SALE, sale_post(stocked, 2, expected_total="45.00"))
    assert r.status_code == 409
    html = r.content.decode()
    assert "The price changed" in html and 'name="expected_total" value="50.00"' in html
    assert not Order.objects.exists()


def test_a_double_submit_creates_one_sale(client, staff, stocked):
    client.force_login(staff)
    data = sale_post(stocked, 2)
    first = client.post(SALE, data)
    second = client.post(SALE, data)
    assert second["Location"] == first["Location"] + "?replay=1"  # FX3 D: a replay says so
    assert Order.objects.count() == 1 and Payment.objects.count() == 1
    assert VariantStock.objects.get(variant=stocked).on_hand == 3


def test_empty_or_malformed_ticket_is_422(client, staff, stocked):
    client.force_login(staff)
    empty = sale_post(stocked)
    empty.update({"variant[]": [], "qty[]": []})
    assert client.post(SALE, empty).status_code == 422
    bad = sale_post(stocked)
    bad["qty[]"] = ["2", "3"]  # lengths differ
    assert client.post(SALE, bad).status_code == 422
    assert client.post(SALE, {**sale_post(stocked), "sale_key": "nope"}).status_code == 422
    assert not Order.objects.exists()


def test_owner_links_a_customer_and_staff_cannot(client, owner, staff, stocked):
    buyer = make_customer()
    client.force_login(staff)
    assert client.post(SALE, sale_post(stocked, customer=str(buyer.pk))).status_code == 403
    assert client.post(QUOTE, {"customer": str(buyer.pk)}).status_code == 403
    assert client.get("/portal/counter-sale/customers/", {"q": "cust"}).status_code == 403
    assert not Order.objects.exists()
    client.force_login(owner)
    reauth(client)
    page = client.get(SALE).content.decode()
    assert "Customer (optional)" in page
    found = client.get("/portal/counter-sale/customers/", {"q": buyer.email}).content.decode()
    assert buyer.email in found
    chosen = client.post(QUOTE, {"customer": str(buyer.pk)}).content.decode()
    assert f'name="customer" value="{buyer.pk}"' in chosen
    response = client.post(SALE, sale_post(stocked, customer=str(buyer.pk)))
    assert response.status_code == 303
    assert Order.objects.get().user_id == buyer.pk


def test_invalid_customer_is_refused_and_nothing_is_sold(client, owner, staff, stocked):
    client.force_login(owner)
    reauth(client)
    for pk in (staff.pk, owner.pk, 999999):
        r = client.post(SALE, sale_post(stocked, customer=str(pk)))
        assert r.status_code == 422
    gone = make_customer()
    gone.is_active = False
    gone.save(update_fields=["is_active"])
    assert client.post(SALE, sale_post(stocked, customer=str(gone.pk))).status_code == 422
    assert not Order.objects.exists()
    assert CustomerProfile.objects.filter(user=gone).exists()  # untouched


def test_done_page_is_for_store_orders_only(client, owner, staff, stocked):
    online = confirmed_c(owner, staff, stocked)
    client.force_login(staff)
    url = reverse("portal:counter_done", kwargs={"number": online.number})
    assert client.get(url).status_code == 404


def test_page_and_quote_query_counts_do_not_grow_with_the_lines(
    client, owner, staff, stocked, variant2, django_assert_max_num_queries
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    stock_up(owner, variant2, 5)
    client.force_login(staff)
    with django_assert_max_num_queries(8):
        client.get(SALE)

    def quote_queries(variants) -> int:
        with CaptureQueriesContext(connection) as ctx:
            r = client.post(
                QUOTE,
                {"variant[]": [v.pk for v in variants], "qty[]": ["1"] * len(variants)},
            )
        assert r.status_code == 200
        return len(ctx)

    one = quote_queries([stocked])
    assert quote_queries([stocked, variant2]) == one
    assert one <= 14
