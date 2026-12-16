"""T48: payment mails are queued from the timeline, only for a balance payment and a refund."""

from decimal import Decimal

import pytest
from django.db import transaction

from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email
from apps.orders.services import ledger_paypal as lp
from apps.orders.services._common import lock_order
from apps.payments.tests.helpers import balance_order, new_a
from integrations.paypal.fake import FakePayPalClient

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def _capture(order, amount, purpose, cid):
    with transaction.atomic():
        return lp.record_verified_capture(
            lock_order(order.pk),
            capture_id=cid,
            amount=D(amount),
            fee=None,
            net=None,
            purpose=purpose,
        )


def _rows(template):
    return list(NotificationOutbox.objects.filter(template=template))


def test_t48_balance_payment_queues_payment_received(owner, staff, stocked):
    order = balance_order(owner, staff, stocked)
    _capture(order, "50.00", "balance", "CAPB1")
    (row,) = _rows("payment_received")
    assert row.to_address == order.email.lower()
    assert row.context["number"] == order.number
    assert FakePayPalClient.calls == []  # no HTTP
    for lang, word, subject in (
        ("en", "We received your payment of €50.00", "Payment received for order"),
        ("it", "Abbiamo ricevuto il tuo pagamento di €50.00", "Pagamento ricevuto per"),
    ):
        mail = render_email(row.template, row.context, lang)
        assert word in mail.html and word in mail.text
        assert subject in mail.subject


def test_t48_full_and_deposit_payments_get_no_extra_mail(stocked):
    order = new_a(stocked)
    _capture(order, "10.00", "deposit", "CAPD1")
    _capture(order, "10.00", "full", "CAPF1")
    assert _rows("payment_received") == []


def test_t48_refund_queues_order_refunded(owner, staff, stocked):
    order = balance_order(owner, staff, stocked)
    pay = _capture(order, "50.00", "balance", "CAPB2")
    with transaction.atomic():
        lp.record_paypal_refund(
            lock_order(order.pk), refund_id="REF1", amount=D("12.50"), related_payment=pay
        )
    (row,) = _rows("order_refunded")
    assert row.context["amount"] == "12.50"
    for lang, word in (("en", "refund of €12.50"), ("it", "rimborso di €12.50")):
        mail = render_email(row.template, row.context, lang)
        assert word in mail.html and word in mail.text
    assert FakePayPalClient.calls == []


def test_t48_dashboard_refund_also_mails_and_dedupes(owner, staff, stocked):
    order = balance_order(owner, staff, stocked)
    pay = _capture(order, "50.00", "balance", "CAPB3")
    with transaction.atomic():
        lp.record_paypal_refund(
            lock_order(order.pk),
            refund_id="REF2",
            amount=D("5.00"),
            related_payment=pay,
            with_credit=False,
        )
    assert len(_rows("order_refunded")) == 1
