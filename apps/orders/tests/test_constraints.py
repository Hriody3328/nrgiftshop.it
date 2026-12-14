"""Every model CHECK / UNIQUE of the orders app: try to violate it, expect IntegrityError."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, IntegrityError, transaction
from django.utils import timezone

from apps.orders.models import (
    Order,
    OrderCost,
    OrderCredit,
    OrderEvent,
    OrderLine,
    OrderLineCost,
    Payment,
)

from .factories import make_line, make_order, make_payment

pytestmark = pytest.mark.django_db
D = Decimal


def refused(fn) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        fn()


# ---- Order -------------------------------------------------------------------------------------
def test_valid_orders_insert():
    assert make_order().pk
    assert make_order(payment_option="B", deposit_amount=D("10.00")).pk
    assert make_order(payment_option="C", deposit_amount=D("0.00")).pk
    store = make_order(channel="store", email=None, delivery_method=None, payment_option=None)
    assert store.pk and store.checkout_key is None


@pytest.mark.parametrize(
    "kw",
    [
        {"status": "weird"},
        {"previous_status": "weird"},
        {"channel": "web"},
        {"delivery_method": "drone"},
        {"payment_option": "D"},
        {"email": None},
        {"email": "   "},
        {"delivery_method": None},
        {"payment_option": None},
        {"subtotal": D("-1.00"), "shipping_fee": D("10.00")},
        {"coupon_discount": D("-1.00"), "shipping_fee": D("10.00")},
        {"savings": D("-1.00")},
        {"shipping_fee": D("-1.00"), "subtotal": D("50.00")},
        {"deposit_amount": D("-0.01")},
        {"deposit_amount": D("999.00")},  # above the total
        {"payment_option": "B", "deposit_amount": D("0.00")},
    ],
)
def test_order_checks(kw):
    refused(lambda: make_order(**kw))


def test_total_must_follow_the_formula_and_be_positive():
    refused(lambda: make_order(total=D("1.00")))  # 50 + 5.90 expected
    refused(
        lambda: Order.objects.create(
            email="a@example.test",
            delivery_method="pickup",
            payment_option="A",
            subtotal=D("0.00"),
            shipping_fee=D("0.00"),
            total=D("0.00"),
        )
    )


def test_store_orders_may_lack_contact_but_online_may_not():
    store = make_order(channel="store", email=None, delivery_method=None, payment_option=None)
    assert store.email is None
    refused(lambda: make_order(channel="online", email=None))


def test_checkout_key_unique_but_many_nulls():
    make_order(checkout_key="k1")
    make_order(checkout_key=None)
    make_order(checkout_key=None)
    refused(lambda: make_order(checkout_key="k1"))


# ---- OrderLine ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "kw",
    [
        {"qty": 0},
        {"qty": 1000},
        {"unit_price": D("30.00")},  # above list
        {"unit_price": D("-1.00")},
        {"coupon_share": D("-0.01")},
        {"coupon_share": D("50.01")},  # more than unit_price * qty
    ],
)
def test_orderline_checks(variant, kw):
    order = make_order()
    refused(lambda: make_line(order, variant, **kw))


def test_gift_note_is_limited_to_200_characters(variant):
    order = make_order()
    assert make_line(order, variant, gift_note="x" * 200).pk
    with pytest.raises(DatabaseError), transaction.atomic():
        make_line(order, variant, gift_note="x" * 201)


def test_orderline_valid_and_unit_below_list(variant):
    order = make_order()
    line = make_line(order, variant, unit_price=D("20.00"), coupon_share=D("40.00"))
    assert line.pk
    # a normal line and an offer line of one variant may coexist
    assert make_line(order, variant).pk


def test_cost_tables_are_one_to_one(variant):
    order = make_order()
    line = make_line(order, variant)
    OrderLineCost.objects.create(order_line=line, cost_total=D("10.00"), profit=D("40.00"))
    refused(lambda: OrderLineCost.objects.create(order_line=line, cost_total=1, profit=1))
    OrderCost.objects.create(order=order, shipping_cost_to_shop=D("3.00"))
    refused(lambda: OrderCost.objects.create(order=order, shipping_cost_to_shop=D("3.00")))
    other = make_order()
    refused(lambda: OrderCost.objects.create(order=other, shipping_cost_to_shop=D("-1")))


def test_cost_columns_do_not_exist_on_order_or_line():
    names = {f.name for f in Order._meta.get_fields()} | {
        f.name for f in OrderLine._meta.get_fields()
    }
    assert not {n for n in names if "cost" in n.replace("cost_row", "")}


# ---- OrderCredit / OrderEvent -------------------------------------------------------------------
def test_credit_checks():
    order = make_order()
    assert OrderCredit.objects.create(order=order, amount=D("5.00"), reason="goodwill").pk
    refused(lambda: OrderCredit.objects.create(order=order, amount=D("0"), reason="x"))
    refused(lambda: OrderCredit.objects.create(order=order, amount=D("-1"), reason="x"))
    refused(lambda: OrderCredit.objects.create(order=order, amount=D("1"), reason="  "))
    refused(lambda: OrderCredit.objects.create(order=order, amount=D("1"), reason=""))


def test_event_inserts():
    assert OrderEvent.objects.create(order=make_order(), type="placed", data={"a": 1}).pk


# ---- Payment ledger (V26) ----------------------------------------------------------------------
def test_staff_rows_valid(staff):
    order = make_order()
    assert make_payment(order, method="cash", recorded_by=staff).pk
    assert make_payment(order, method="card_terminal", reference="SLIP-1").pk
    assert make_payment(order, method="bank_transfer", reference="CRO 123").pk


@pytest.mark.parametrize(
    "kw",
    [
        {"amount": D("0")},
        {"amount": D("-1")},
        {"kind": "gift"},
        {"method": "bitcoin"},
        {"method": "card_terminal", "reference": ""},
        {"method": "card_terminal", "reference": "   "},
        {"method": "bank_transfer", "reference": ""},
        {"paypal_capture_id": "CAP1"},  # non-PayPal row with PayPal data
        {"paypal_refund_id": "R1"},
        {"paypal_event_key": "E1"},
        {"paypal_fee": D("1.00")},
        {"verified_at": "2026-01-01T00:00:00Z"},
        {"kind": "reversal"},  # needs related_payment
        {"kind": "reinstatement"},
    ],
)
def test_ledger_non_paypal_checks(kw):
    order = make_order()
    refused(lambda: make_payment(order, **kw))


def paypal(order, **kw):
    values = {
        "method": "paypal",
        "paypal_capture_id": "CAP-1",
        "reference": "",
        "verified_at": timezone.now(),
    }
    values.update(kw)
    return make_payment(order, **values)


def test_ledger_paypal_shape(staff):
    order = make_order()
    assert paypal(order).pk
    refused(lambda: paypal(order, paypal_capture_id=None))  # a PayPal payment needs the capture
    refused(lambda: paypal(make_order(), recorded_by=staff, paypal_capture_id="CAP-2"))
    refused(
        lambda: make_payment(order, kind="refund", method="paypal")  # no id at all
    )
    refused(
        lambda: make_payment(
            order, kind="refund", method="paypal", paypal_capture_id="CAP-9"
        )  # a refund needs the refund id
    )
    assert make_payment(order, kind="refund", method="paypal", paypal_refund_id="RF-1").pk


def test_ledger_paypal_uniques():
    order = make_order()
    first = paypal(order, paypal_capture_id="CAP-U", paypal_event_key="EV-1")
    refused(lambda: paypal(make_order(), paypal_capture_id="CAP-U"))  # one capture, one payment
    refused(lambda: paypal(order, paypal_capture_id="CAP-V", paypal_event_key="EV-1"))
    make_payment(order, kind="refund", method="paypal", paypal_refund_id="RF-U")
    refused(lambda: make_payment(order, kind="refund", method="paypal", paypal_refund_id="RF-U"))
    # the same capture id may appear on a non-payment row (a reversal points at it)
    assert make_payment(
        order,
        kind="reversal",
        method="paypal",
        paypal_capture_id="CAP-U",
        paypal_event_key="EV-2",
        related_payment=first,
    ).pk


def test_bank_reference_unique_for_payments_only():
    order = make_order()
    make_payment(order, method="bank_transfer", reference="CRO-1")
    refused(lambda: make_payment(make_order(), method="bank_transfer", reference="CRO-1"))
    # a card slip may reuse a text; cash and refunds are not in the unique
    make_payment(order, method="card_terminal", reference="CRO-1")
    first = Payment.objects.get(reference="CRO-1", method="bank_transfer")
    assert make_payment(
        order, kind="reversal", method="bank_transfer", reference="CRO-1", related_payment=first
    ).pk


def test_related_payment_self_fk():
    order = make_order()
    pay = make_payment(order)
    rev = make_payment(order, kind="reversal", related_payment=pay, amount=D("4.00"))
    assert rev.related_payment_id == pay.pk
