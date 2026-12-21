# ruff: noqa: F401, F811  (pytest fixtures are imported, then used as test arguments)

import pytest
from django.utils import translation

from apps.orders.models import Order, OrderStatus, PaymentMethod
from apps.payments.models import AttemptStatus, RefundReason, RefundStatus
from apps.payments.tests.conftest import (
    category,
    customer,
    fake_paypal,
    make_product,
    owner,
    shop_ready,
    staff,
    stocked,
    variant,
    variant2,
)
from apps.payments.tests.helpers import balance_order
from apps.portal.payments.selectors import CHOICE_LABELS, choice_label
from apps.portal.tests.test_payments_portal import (
    cancelling,
    collect_url,
    money_url,
    reauth,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture(autouse=True)
def italian_stored_language(owner, staff):  # the stored language must not leak into the portal
    for user in (owner, staff):
        user.language = "it"
        user.save(update_fields=["language"])


def test_money_panel_is_in_english_for_italian_users(client, owner, stocked):
    order, _capture = cancelling(stocked, owner)
    client.force_login(owner)
    reauth(client)
    html = client.get(money_url(order)).content.decode()
    assert "Ledger" in html and "PayPal payment attempts" in html
    assert "Refund through PayPal" in html
    assert "Order cancelled" in html  # the refund reason label
    assert "Registro" not in html and "Ordine annullato" not in html


def test_collect_page_is_in_english_for_italian_users(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(staff)
    html = client.post(collect_url(order)).content.decode()
    assert "Waiting for payment" in html or "QR code" in html
    assert "In attesa del pagamento" not in html and "Codice QR per pagare" not in html


def test_review_flag_text_is_in_english_for_italian_users(client, owner, stocked):
    order, _capture = cancelling(stocked, owner)
    Order.objects.filter(pk=order.pk).update(needs_review=True, review_reason="dashboard_refund")
    client.force_login(owner)
    reauth(client)
    html = client.get(money_url(order)).content.decode()
    assert "This order needs review" in html
    assert "A refund was made in the PayPal dashboard" in html
    assert "Questo ordine richiede una verifica" not in html


def test_every_model_choice_has_a_label():
    expected = {
        "order_status": OrderStatus.values,
        "method": PaymentMethod.values,
        "attempt_status": AttemptStatus.values,
        "refund_status": RefundStatus.values,
        "refund_reason": RefundReason.values,
    }
    for kind, values in expected.items():
        assert set(CHOICE_LABELS[kind]) == set(values), kind
    with translation.override("en"):
        assert choice_label("method", "bank_transfer") == "Bank transfer"
    assert choice_label("method", "other") == "other"
