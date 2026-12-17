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
def italian(owner, staff):
    for user in (owner, staff):
        user.language = "it"
        user.save(update_fields=["language"])


def test_money_panel_is_in_italian(client, owner, stocked):
    order, _capture = cancelling(stocked, owner)
    client.force_login(owner)
    reauth(client)
    html = client.get(money_url(order)).content.decode()
    assert "Registro" in html and "Tentativi di pagamento PayPal" in html
    assert "Rimborsa tramite PayPal" in html
    assert "Ordine annullato" in html  # the refund reason label
    assert "Order cancelled" not in html and "Ledger" not in html
    assert "Completed" not in html and "Captured" not in html


def test_collect_page_is_in_italian(client, staff, owner, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    client.force_login(staff)
    html = client.post(collect_url(order)).content.decode()
    assert "Codice QR per pagare" in html or "In attesa del pagamento" in html
    assert "Waiting for payment" not in html


def test_review_flag_text_is_in_italian(client, owner, stocked):
    order, _capture = cancelling(stocked, owner)
    Order.objects.filter(pk=order.pk).update(needs_review=True, review_reason="dashboard_refund")
    client.force_login(owner)
    reauth(client)
    html = client.get(money_url(order)).content.decode()
    assert "Questo ordine richiede una verifica" in html
    assert "Un rimborso è stato fatto nella dashboard PayPal" in html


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
