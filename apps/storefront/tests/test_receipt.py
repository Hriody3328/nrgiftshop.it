# ruff: noqa: F401, F811, RUF001  (fixtures imported from the orders tests; en dash is the text)
"""plan-007 S1: the printable receipt (T67)."""

import pytest

from apps.orders.tests.conftest import category, make_product, owner, shop_ready
from apps.orders.tests.svc import make_customer, paypal_in, place, stock_up
from apps.storefront.tests.account_helpers import INLINE_SCRIPT, STYLE_ATTR, _account_env, u
from apps.storefront.tests.test_checkout_views import COST_SENTINEL

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def stocked(owner, make_product):
    item = make_product("Rosa").variants.get()
    stock_up(owner, item, 50, cost=COST_SENTINEL)
    return item


def test_owner_gets_the_receipt(client, stocked):
    mine = make_customer()
    order = place((stocked, 2), user=mine).order
    paypal_in(order, "10.00")
    client.force_login(mine)
    r = client.get(u("order_receipt", order.number))
    assert r.status_code == 200
    html = r.text
    assert order.number in html and "Rosa" in html and "Order summary – not a tax document" in html
    assert "data-print" in html and "print.js" in html and "receipt.css" in html
    assert "PayPal" in html and "To pay" in html
    assert r["Cache-Control"] == "no-store" and r["X-Robots-Tag"] == "noindex"
    assert COST_SENTINEL not in html
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


def test_italian_receipt_says_non_fiscale(client, stocked):
    mine = make_customer()
    order = place((stocked, 1), user=mine).order
    client.force_login(mine)
    html = client.get(u("order_receipt", order.number, lang="it")).text
    assert "Riepilogo ordine – documento non fiscale" in html


def test_guest_with_a_grant_gets_the_receipt(client, stocked):
    placed = place((stocked, 1), user=None)
    number = placed.order.number
    assert client.get(u("order_receipt", number)).status_code == 404
    client.get(u("order", number) + f"?t={placed.raw_token}")
    assert client.get(u("order_receipt", number)).status_code == 200


def test_everyone_else_gets_404(client, stocked):
    order = place((stocked, 1), user=make_customer()).order
    assert client.get(u("order_receipt", order.number)).status_code == 404
    client.force_login(make_customer())
    assert client.get(u("order_receipt", order.number)).status_code == 404
    assert client.get(u("order_receipt", "bad")).status_code == 404
    assert client.get(u("order_receipt", "NR-2026-999999")).status_code == 404


def test_print_js_is_a_static_file_and_no_inline_handler(client, stocked):
    from django.contrib.staticfiles import finders

    assert finders.find("storefront/js/print.js")
    mine = make_customer()
    order = place((stocked, 1), user=mine).order
    client.force_login(mine)
    assert "onclick" not in client.get(u("order_receipt", order.number)).text


def test_receipt_shows_no_paypal_ids_notes_or_references(client, stocked):  # S03 (T67)
    from django.utils import timezone

    from apps.orders.models import Payment

    mine = make_customer()
    order = place((stocked, 1), user=mine).order
    Payment.objects.create(
        order=order, kind="payment", method="paypal", amount="5.00",
        paypal_capture_id="CAPTURE-ID-RCPT",
        verified_at=timezone.now(), note="NOTE-RCPT", reference="REF-RCPT",
    )  # fmt: skip
    client.force_login(mine)
    html = client.get(u("order_receipt", order.number)).text
    for secret in ("CAPTURE-ID-RCPT", "NOTE-RCPT", "REF-RCPT"):
        assert secret not in html
    assert order.access_token_hash not in html
