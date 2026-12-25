"""plan-012 AC10: the return mails (online orders with an email only)."""

from decimal import Decimal

import pytest
from django.utils import timezone

from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email
from apps.orders.models import (
    CustomerReturn,
    CustomerReturnLine,
    OrderCredit,
    OrderEvent,
    Payment,
    ReturnRefund,
)
from apps.orders.selectors import CUSTOMER_EVENTS
from apps.orders.services._returns_common import return_event
from apps.orders.services.returns import approve_return, reject_return
from apps.shop.models import ShopSettings

from .return_helpers import counter_sale, delivered_online, make_return

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def order(owner, staff, variant):
    ShopSettings.objects.update(
        address_street="Via Roma 9", address_cap="50100", address_city="Firenze"
    )
    return delivered_online(owner, staff, variant, qty=2)


def mails(kind):
    return list(NotificationOutbox.objects.filter(template=f"order_return_{kind}"))


def text_of(row, language="en"):
    mail = render_email(row.template, row.context, language)
    return f"{mail.subject}\n{mail.text}\n{mail.html}"


def test_approved_mail(order, owner, staff):
    ret = make_return(order, staff, reason="damaged", note="private note")[0]
    assert mails("approved") == []
    approve_return(ret.pk, actor=owner, expected_status="requested")
    approve_return(ret.pk, actor=owner, expected_status="requested")
    (row,) = mails("approved")
    assert row.to_address == order.email.lower()
    assert row.dedupe_key == f"order-{order.pk}-return-{ret.pk}-approved"
    assert "private note" not in str(row.context)
    for language, words in (("en", "return postage"), ("it", "spese di spedizione del reso")):
        body = text_of(row, language)
        assert ret.number in body and "Via Roma 9" in body and "1 x Rosa" in body
        assert words in body
    # the event fired twice queues one mail
    event = OrderEvent.objects.get(type="return_approved")
    return_event(order, CustomerReturn.objects.get(pk=ret.pk), event.type, actor=owner)
    assert len(mails("approved")) == 1


def test_no_postage_note_for_a_changed_mind(order, owner):
    make_return(order, owner)
    (row,) = mails("approved")
    assert "return postage" not in text_of(row)


def test_rejected_mail_carries_the_reason(order, owner, staff):
    ret = make_return(order, staff)[0]
    reject_return(ret.pk, actor=owner, reason="Used item", expected_status="requested")
    (row,) = mails("rejected")
    assert row.context["reason"] == "Used item"
    assert "Used item" in text_of(row) and "Used item" in text_of(row, "it")


def finish(order, ret, *, money: bool, owner):
    """Stand-in for the refund steps (A3b): a received return with completed parts."""
    CustomerReturnLine.objects.filter(customer_return=ret).update(
        qty_restock=1, qty_damaged=0, first_unit=1, value=D("25.00")
    )
    CustomerReturn.objects.filter(pk=ret.pk).update(
        status="received", goods_value=D("25.00"), received_at=timezone.now()
    )
    if money:
        source = Payment.objects.get(order=order, kind="payment")
        refund = Payment.objects.create(
            order=order, kind="refund", method="cash", amount=D("25.00"), related_payment=source
        )
        ReturnRefund.objects.create(
            customer_return=ret,
            kind="manual",
            source_payment=source,
            amount=D("25.00"),
            status="completed",
            refund_payment=refund,
        )
    else:
        credit = OrderCredit.objects.create(order=order, amount=D("25.00"), reason="return")
        ReturnRefund.objects.create(
            customer_return=ret,
            kind="credit",
            amount=D("25.00"),
            status="completed",
            credit=credit,
        )
    CustomerReturn.objects.filter(pk=ret.pk).update(status="refunded", refund_total=D("25.00"))
    return_event(order, CustomerReturn.objects.get(pk=ret.pk), "return_refunded", actor=owner)


@pytest.mark.parametrize("money", [True, False])
def test_refunded_mail(order, owner, money):
    ret = make_return(order, owner)[0]
    finish(order, ret, money=money, owner=owner)
    (row,) = mails("refunded")
    body = text_of(row)
    if money:
        assert (row.context["shop_amount"], row.context["paypal_amount"]) == ("25.00", "")
        assert "€25.00" in body and "PayPal" not in body
    else:
        assert "nothing more was due back" in body and "€25.00" not in body
        assert "non c'era altro" in render_email(row.template, row.context, "it").text


def test_a_counter_sale_and_an_order_without_email_send_nothing(owner, staff, variant, order):
    make_return(counter_sale(owner, staff, variant), owner)
    assert mails("approved") == []
    ret = make_return(order, staff)[0]
    order.email = ""  # in memory: the column is frozen
    return_event(order, ret, "return_approved", actor=owner)
    assert mails("approved") == []


def test_customer_timeline_types():
    assert {"return_approved", "return_refunded", "partially_returned", "returned"} <= (
        CUSTOMER_EVENTS
    )
    assert "return_requested" in CUSTOMER_EVENTS
