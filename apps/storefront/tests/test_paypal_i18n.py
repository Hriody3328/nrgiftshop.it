# ruff: noqa: F401, F811  (fixtures imported from the PayPal page tests)
"""plan-006: the customer pay pages in Italian."""

import pytest
from django.urls import reverse

from apps.orders.tests.conftest import staff
from apps.payments.tests.helpers import script_paid, start
from apps.storefront.tests.test_checkout_views import (
    _env,
    category,
    make_product,
    owner,
    shop_ready,
    stocked,
    u,
)
from apps.storefront.tests.test_paypal_pages import (
    _fake,
    _login_with_token,
    a_client,
    a_placed,
    done,
    ready,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


def test_done_page_buttons_are_in_italian(client, a_placed):
    _login_with_token(client, a_placed)
    r = client.get(u("checkout_done", a_placed.order.number, lang="it"))
    assert r.status_code == 200
    html = r.text
    assert "Importo da pagare" in html and "Amount to pay" not in html
    assert "Caricamento dei pulsanti di pagamento" in html
    assert "Serve aiuto? Contattaci" in html


def test_done_page_after_payment_is_in_italian(client, a_placed):
    _login_with_token(client, a_placed)
    att = start(a_placed.order, "full")
    script_paid(att)
    cap = client.post(reverse("payments:capture_attempt", args=[att.paypal_order_id]))
    assert cap.status_code == 200
    r = client.get(u("checkout_done", a_placed.order.number, lang="it"))
    assert "Pagamento ricevuto" in r.text and "Payment received" not in r.text


def test_tracking_pay_link_is_in_italian(client, ready):
    client.force_login(ready.user)
    r = client.get(u("order", ready.number, lang="it"))
    assert r.status_code == 200
    assert "Paga il saldo di €50.00" in r.text and "Pay the balance" not in r.text


def test_pay_page_is_in_italian(client, ready):
    client.force_login(ready.user)
    r = client.get(u("order_pay", ready.number, lang="it"))
    assert r.status_code == 200
    assert "Paga il tuo ordine" in r.text and "Saldo da pagare" in r.text
    assert "Pay your order" not in r.text
