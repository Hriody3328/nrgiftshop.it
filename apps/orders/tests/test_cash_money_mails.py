"""T43b service part (Q10): "Payment received" and "Refunded" for cash / manual money."""

from decimal import Decimal

import pytest

from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email
from apps.orders.models import Payment
from apps.orders.pin import pin_for
from apps.orders.pricing import QuoteItem
from apps.orders.services import ledger, lifecycle
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import confirmed_c, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def corder(owner, staff, variant):
    stock_up(owner, variant, 20)
    return confirmed_c(owner, staff, variant)  # total 50.00


def rows(template):
    return list(NotificationOutbox.objects.filter(template=template))


def test_record_payment_queues_one_payment_received_mail(corder, staff):
    pay = ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    (row,) = rows("order_cash_received")
    assert row.to_address == corder.email.lower()
    assert row.context == {"number": corder.number, "name": corder.name, "amount": "20.00"}
    assert row.dedupe_key == f"order-{corder.pk}-cash-received-{pay.pk}"
    ledger.record_staff_payment(corder, method="cash", amount=D("5"), actor=staff)
    assert len(rows("order_cash_received")) == 2  # a second payment is a second mail


def test_collect_and_deliver_queues_the_mail(corder, staff):
    lifecycle.ready(corder, actor=staff)
    corder.refresh_from_db()
    lifecycle.collect_and_deliver(
        corder,
        actor=staff,
        method="cash",
        amount=D("50"),
        pin=pin_for(corder.pk, corder.pin_version),
    )
    (row,) = rows("order_cash_received")
    assert row.context["amount"] == "50.00"


def test_a_counter_sale_sends_no_mail(owner, variant, staff):
    stock_up(owner, variant, 5)
    create_counter_sale([QuoteItem(variant.pk, 1)], CounterPayment("cash"), actor=staff)
    assert rows("order_cash_received") == []


def test_manual_refund_queues_refunded_once_and_credit_reversal_send_nothing(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("50"), actor=staff)
    ledger.reverse_staff_payment(row.pk, amount=D("1"), reason="typo", actor=owner, **panel(row.pk))
    assert rows("order_manual_refunded") == []
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    refund = ledger.record_manual_refund(
        row.pk,
        amount=D("10"),
        reason="x",
        reason_code="cancel",
        actor=owner,
        **panel(row.pk),
    )
    (mail,) = rows("order_manual_refunded")
    assert mail.context["amount"] == "10.00"
    assert mail.dedupe_key == f"order-{corder.pk}-manual-refunded-{refund.pk}"
    assert Payment.objects.filter(kind="refund").count() == 1


def test_credit_sends_no_mail(corder, owner):
    ledger.record_credit(corder, amount=D("5"), reason="g", actor=owner, **panel(corder))
    assert rows("order_cash_received") == [] and rows("order_manual_refunded") == []


@pytest.mark.parametrize(
    ("template", "en", "it"),
    [
        (
            "order_cash_received",
            "We recorded your payment of €20.00",
            "Abbiamo registrato il tuo pagamento di €20.00",
        ),
        (
            "order_manual_refunded",
            "We issued a refund of €20.00",
            "Abbiamo emesso un rimborso di €20.00",
        ),
    ],
)
def test_the_templates_render_in_both_languages(template, en, it):
    ctx = {"number": "NR-1", "name": "Maria", "amount": "20.00"}
    for lang, word in (("en", en), ("it", it)):
        mail = render_email(template, ctx, lang)
        assert word in mail.html and word in mail.text and "NR-1" in mail.subject
