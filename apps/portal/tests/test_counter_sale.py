"""T42: the counter sale pages: find, live quote, the sale POST (cash / card / bank, short stock,
price drift, double submit, linked customer, coupon-free form) and the done page."""

# ruff: noqa: F811  (pytest fixtures are imported, then used as test arguments)

import re
from decimal import Decimal
from uuid import uuid4

import pytest
from django.urls import reverse

from apps.accounts.models import CustomerProfile
from apps.marketing.models import CouponUse
from apps.marketing.tests.conftest import make_coupon  # noqa: F401  (fixture)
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


def test_page_has_a_key_a_method_select_and_an_optional_code_box(client, staff, settings):
    settings.PAYPAL_MERCHANT_ID = ""  # plan-024: PayPal QR is offered only when configured
    client.force_login(staff)
    response = client.get(SALE)
    html = response.content.decode()
    assert re.search(r'name="sale_key" value="[0-9a-f-]{36}"', html)
    assert 'value="cash"' in html and 'value="card_terminal"' in html
    assert 'value="bank_transfer"' in html and "paypal" not in html.lower()
    # the discount code is typed in the dialog
    assert 'hx-get="/portal/counter-sale/extras/?modal=1"' in html
    dialog = client.get("/portal/counter-sale/extras/?modal=1", HTTP_HX_REQUEST="true")
    assert 'name="coupon"' in dialog.content.decode()
    assert "Discount code (optional)" in dialog.content.decode()
    assert "Link a customer" not in html  # staff cannot link a customer
    assert "Customer (optional)" in html and 'name="contact_email"' in html  # but may type contact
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


def test_card_sale_needs_a_reference_and_paypal_is_not_a_method(client, staff, stocked, settings):
    settings.PAYPAL_MERCHANT_ID = ""  # plan-024: PayPal QR is offered only when configured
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
    dialog = client.get("/portal/counter-sale/extras/?modal=1", HTTP_HX_REQUEST="true")
    assert "Customer account" in dialog.content.decode()
    found = client.get("/portal/counter-sale/customers/", {"q": buyer.email}).content.decode()
    assert buyer.email in found
    chosen = client.post(QUOTE, {"customer": str(buyer.pk)}).content.decode()
    assert f'name="customer" value="{buyer.pk}"' in chosen
    response = client.post(SALE, sale_post(stocked, customer=str(buyer.pk)))
    assert response.status_code == 303
    assert Order.objects.get().user_id == buyer.pk


def test_linked_customer_makes_the_contact_card_read_only(client, owner, staff, stocked):
    buyer = make_customer()
    client.force_login(owner)
    reauth(client)
    assert 'name="contact_email"' in client.get(SALE).content.decode()
    # the quote swap re-renders the card out of band, without inputs
    quote = client.post(QUOTE, {"customer": str(buyer.pk), "contact_name": "Typed"})
    html = quote.content.decode()
    assert 'id="sa-contact"' in html and 'hx-swap-oob="true"' in html
    assert 'name="contact_' not in html and buyer.email in html
    # a full page render with a linked customer (refused sale) has no contact inputs either
    bad = client.post(SALE, sale_post(stocked, qty=0, customer=str(buyer.pk)))
    assert 'name="contact_' not in bad.content.decode()
    # removing the customer brings the typed values back
    back = client.post(QUOTE, {"op": "clear_customer", "contact_name": "Typed"}).content.decode()
    assert 'name="contact_name"' in back and 'value="Typed"' in back


def test_done_page_names_a_linked_account_without_a_full_name(client, owner, stocked):
    buyer = make_customer()
    buyer.full_name = ""
    buyer.save(update_fields=["full_name"])
    client.force_login(owner)
    reauth(client)
    response = client.post(SALE, sale_post(stocked, customer=str(buyer.pk)))
    assert response.status_code == 303
    html = client.get(response["Location"]).content.decode()
    assert buyer.email in html and "Walk-in customer" not in html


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


# --- an optional discount code (plan-011 K20, D9, Q-A) ---------------------------------
def quote_post(variant, qty=2, **extra):
    return {"variant[]": [str(variant.pk)], "qty[]": [str(qty)], **extra}


def test_quote_prices_the_code_and_carries_it_on_the_ticket(client, staff, stocked, make_coupon):
    make_coupon("NATALE10")
    client.force_login(staff)
    html = client.post(QUOTE, quote_post(stocked, coupon="natale10")).content.decode()
    assert "coupon-line--applied" in html and "NATALE10" in html and "-€5.00" in html
    assert (
        'name="coupon_code" value="NATALE10"' in html
        and 'name="expected_total" value="45.00"' in html
    )
    assert 'id="sale-total"' in html and "€45.00" in html
    # the next change (+1) keeps pricing the code the ticket carries
    again = client.post(
        QUOTE, quote_post(stocked, 2, coupon_code="NATALE10", op="inc", v=str(stocked.pk))
    ).content.decode()
    assert 'name="expected_total" value="67.50"' in again and "-€7.50" in again
    # an empty box clears it
    cleared = client.post(QUOTE, quote_post(stocked, coupon="", coupon_code="NATALE10"))
    assert 'name="expected_total" value="50.00"' in cleared.content.decode()
    assert "coupon-line" not in cleared.content.decode()


def test_quote_shows_why_a_code_does_not_apply(client, staff, stocked):
    client.force_login(staff)
    html = client.post(QUOTE, quote_post(stocked, coupon="NOPE")).content.decode()
    assert "This code is not valid." in html and 'name="expected_total" value="50.00"' in html
    assert 'name="coupon_code" value="NOPE"' in html


def test_the_sale_with_a_code_matches_the_preview_and_uses_the_coupon(
    client, staff, stocked, make_coupon
):
    coupon = make_coupon("NATALE10")
    client.force_login(staff)
    preview = client.post(QUOTE, quote_post(stocked, coupon="NATALE10")).content.decode()
    shown = re.search(r'name="expected_total" value="([0-9.]+)"', preview).group(1)
    response = client.post(
        SALE, sale_post(stocked, 2, expected_total=shown, coupon_code="NATALE10")
    )
    assert response.status_code == 303
    order = Order.objects.get()
    assert f"{order.total:.2f}" == shown == "45.00"
    assert order.coupon_code == "NATALE10" and order.coupon_discount == D("5.00")
    assert Payment.objects.get(order=order).amount == D("45.00")
    use = CouponUse.objects.get(coupon=coupon)
    assert use.order_id == order.pk and use.state == "consumed"
    assert (
        "NATALE10"
        in client.get(
            reverse("portal:order_detail", kwargs={"number": order.number})
        ).content.decode()
    )


def test_a_sale_priced_without_the_code_is_409_when_the_code_is_sent(
    client, staff, stocked, make_coupon
):
    make_coupon("NATALE10")
    client.force_login(staff)
    r = client.post(SALE, sale_post(stocked, 2, expected_total="50.00", coupon_code="NATALE10"))
    assert r.status_code == 409 and "The price changed" in r.content.decode()
    assert 'name="expected_total" value="45.00"' in r.content.decode()
    assert not Order.objects.exists() and not CouponUse.objects.exists()


def test_a_code_that_does_not_apply_refuses_the_sale_with_its_reason(
    client, staff, stocked, make_coupon
):
    make_coupon("BIGONLY", min_subtotal=D("500"))
    client.force_login(staff)
    for code, text in (("NOPE", "This code is not valid."), ("BIGONLY", "Add a little more")):
        r = client.post(SALE, sale_post(stocked, 2, expected_total="50.00", coupon_code=code))
        assert r.status_code == 409, code
        assert text in r.content.decode(), code
        assert f'name="coupon_code" value="{code}"' in r.content.decode()  # the ticket is kept
    assert not Order.objects.exists() and not CouponUse.objects.exists()
    assert VariantStock.objects.get(variant=stocked).on_hand == 5


def test_a_personal_coupon_needs_a_linked_customer(client, owner, staff, stocked, make_coupon):
    buyer = make_customer()
    make_coupon("MARIA-ONLY", personal=True, recipients=(buyer.email,))
    client.force_login(staff)
    r = client.post(SALE, sale_post(stocked, 2, expected_total="50.00", coupon_code="MARIA-ONLY"))
    assert r.status_code == 409 and not Order.objects.exists()
    client.force_login(owner)
    reauth(client)
    quote = client.post(QUOTE, quote_post(stocked, coupon="MARIA-ONLY", customer=str(buyer.pk)))
    assert "coupon-line--applied" in quote.content.decode()
    ok = client.post(
        SALE,
        sale_post(
            stocked, 2, expected_total="45.00", coupon_code="MARIA-ONLY", customer=str(buyer.pk)
        ),
    )
    assert ok.status_code == 303 and Order.objects.get().user_id == buyer.pk


# --- offers: the ticket groups the parts of a split line (plan-010 A3) -----------------
def test_quote_shows_both_parts_of_a_split_with_an_offer_tag(client, staff, stocked):
    from apps.orders.pricing_providers import (
        isolated_registry,
        register_facts_loader,
        register_provider,
    )
    from apps.orders.tests.pricing_helpers import FakeOffer

    fake = FakeOffer({stocked.pk: (11, 2, "20.00", "s1", "left")})
    client.force_login(staff)
    with isolated_registry():
        register_provider("offer", fake)
        register_facts_loader("offer", fake.loader, always=True)
        r = client.post(QUOTE, quote_post(stocked, qty=5))
    html = r.content.decode()
    assert r.status_code == 200
    assert html.count('name="variant[]"') == 1  # one ticket line, two priced parts
    assert "2 × €20.00" in html and "3 × €25.00" in html  # noqa: RUF001
    assert html.count('<span class="p-pill">Offer</span>') == 1
    assert "€115.00" in html and "style=" not in html
    assert [p.qty for p in r.context["ticket"][0].parts] == [2, 3]


def test_search_and_ticket_show_the_photo(client, staff, stocked):
    """Owner 2026-12-29: the product photo stands before the name in the results and the ticket;
    a product without a photo shows the gift icon."""
    client.force_login(staff)
    found = client.get("/portal/counter-sale/find/", {"q": stocked.sku}).content.decode()
    assert 'class="sa-chip sa-chip-img"' in found and "sa-thumb" in found
    ticket = client.post("/portal/counter-sale/quote/", {"op": "add", "v": str(stocked.pk)})
    assert "sa-line-thumb" in ticket.content.decode()


def test_contact_card_is_folded_until_something_is_typed(client, staff, stocked):
    client.force_login(staff)
    page = client.get(SALE).content.decode()
    assert '<details class="sa-fold">' in page  # closed for a walk-in customer
    typed = client.post(
        "/portal/counter-sale/quote/", {"op": "add", "v": str(stocked.pk), "contact_name": "Ann"}
    )
    assert typed.status_code == 200
