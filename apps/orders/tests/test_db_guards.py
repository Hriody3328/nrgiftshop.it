"""V30 triggers: append-only, no delete, frozen money, frozen line prices. Each one is violated
through the ORM and through raw SQL."""

from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.orders.models import Order, OrderCredit, OrderEvent, OrderLine, Payment

from .factories import make_line, make_order, make_payment

pytestmark = pytest.mark.django_db
D = Decimal


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def refused_sql(statement: str, params: list | None = None) -> None:
    with pytest.raises(DatabaseError), transaction.atomic():
        sql(statement, params)


def refused(fn) -> None:
    with pytest.raises(DatabaseError), transaction.atomic():
        fn()


@pytest.fixture
def order(variant):
    o = make_order()
    make_line(o, variant)
    return o


def test_payment_is_append_only(order):
    pay = make_payment(order)
    refused(lambda: Payment.objects.filter(pk=pay.pk).update(note="x"))
    refused(lambda: Payment.objects.filter(pk=pay.pk).delete())
    refused_sql("UPDATE orders_payment SET amount = 1 WHERE id = %s", [pay.pk])
    refused_sql("DELETE FROM orders_payment WHERE id = %s", [pay.pk])
    pay.note = "changed"
    with pytest.raises(DatabaseError), transaction.atomic():
        pay.save()


def test_credit_is_append_only(order):
    credit = OrderCredit.objects.create(order=order, amount=D("1.00"), reason="r")
    refused(lambda: OrderCredit.objects.filter(pk=credit.pk).update(reason="other"))
    refused_sql("DELETE FROM orders_ordercredit WHERE id = %s", [credit.pk])


def test_event_is_append_only(order):
    event = OrderEvent.objects.create(order=order, type="placed")
    refused(lambda: OrderEvent.objects.filter(pk=event.pk).update(type="x"))
    refused_sql("DELETE FROM orders_orderevent WHERE id = %s", [event.pk])


def test_orders_and_lines_are_never_deleted(order):
    line = order.lines.get()
    refused_sql("DELETE FROM orders_orderline WHERE id = %s", [line.pk])
    refused_sql("DELETE FROM orders_order WHERE id = %s", [order.pk])


@pytest.mark.parametrize(
    "column",
    ["subtotal", "savings", "coupon_discount", "shipping_fee", "total", "deposit_amount"],
)
def test_frozen_money_columns(column):
    order = make_order(deposit_amount=D("1.00"))
    refused_sql(f"UPDATE orders_order SET {column} = {column} + 0 + 1 WHERE id = %s", [order.pk])  # noqa: S608


def test_total_cannot_change_even_keeping_the_formula():
    order = make_order()
    refused_sql(
        "UPDATE orders_order SET subtotal = subtotal + 1, total = total + 1 WHERE id = %s",
        [order.pk],
    )


def test_number_and_channel_are_frozen():
    order = make_order()
    refused_sql("UPDATE orders_order SET number = 'NR-1' WHERE id = %s", [order.pk])
    refused_sql("UPDATE orders_order SET channel = 'store' WHERE id = %s", [order.pk])


def test_status_flags_tokens_pin_and_timestamps_stay_editable():
    order = make_order()
    now = timezone.now()
    Order.objects.filter(pk=order.pk).update(payment_option="C")  # A -> C while New is allowed
    Order.objects.filter(pk=order.pk).update(
        status="confirmed",
        previous_status="new",
        needs_review=True,
        review_reason="check",
        expires_at=now,
        access_token_hash="a" * 64,
        token_expires_at=now,
        pay_token_hash="b" * 64,
        pay_token_expires_at=now,
        pay_token_used_at=now,
        pin_version=2,
        pin_failures=3,
        confirmed_at=now,
        user=None,
        placed_ip_key="",
    )
    order.refresh_from_db()
    assert (order.status, order.pin_version, order.payment_option) == ("confirmed", 2, "C")
    order.shipped_at = now
    order.save()  # a full save writes every column with the same money values: allowed


@pytest.mark.parametrize(
    ("column", "value"),
    [("qty", "3"), ("list_price", "26.00"), ("unit_price", "24.00"), ("coupon_share", "1.00")],
)
def test_frozen_line_columns(order, column, value):
    line = order.lines.get()
    refused_sql(f"UPDATE orders_orderline SET {column} = {value} WHERE id = %s", [line.pk])  # noqa: S608


def test_line_order_and_variant_are_frozen(order, variant2):
    line = order.lines.get()
    other = make_order()
    refused(lambda: OrderLine.objects.filter(pk=line.pk).update(order=other))
    refused(lambda: OrderLine.objects.filter(pk=line.pk).update(variant=variant2))


def test_line_gift_note_and_snapshot_text_stay_editable(order):
    line = order.lines.get()
    OrderLine.objects.filter(pk=line.pk).update(gift_note="new note", gift_wrap=True)
    line.refresh_from_db()
    assert (line.gift_note, line.gift_wrap) == ("new note", True)


def test_insert_is_not_blocked_by_the_frozen_triggers(variant):
    order = make_order(subtotal=D("12.34"), shipping_fee=D("1.00"))
    assert make_line(order, variant, coupon_share=D("1.00")).pk


# --- 0003_more_guards ------------------------------------------------------------------------
def test_a_paypal_payment_row_needs_verified_at(order):
    refused(
        lambda: make_payment(
            order, method="paypal", paypal_capture_id="CAP-NV", reference="", verified_at=None
        )
    )
    assert make_payment(
        order,
        method="paypal",
        paypal_capture_id="CAP-V1",
        reference="",
        verified_at=timezone.now(),
    ).pk
    # refunds and reversals are not captures: no verified_at needed
    assert make_payment(order, kind="refund", method="paypal", paypal_refund_id="RF-NV").pk


def test_related_payment_must_belong_to_the_same_order_and_have_the_right_kind(order):
    own = make_payment(order, method="cash", amount=D("10.00"))
    other = make_payment(make_order(), method="cash", amount=D("10.00"))
    refused(lambda: make_payment(order, kind="reversal", method="cash", related_payment=other))
    refused(lambda: make_payment(order, kind="refund", method="cash", related_payment=other))
    reversal = make_payment(order, kind="reversal", method="cash", related_payment=own)
    refused(lambda: make_payment(order, kind="reversal", method="cash", related_payment=reversal))
    refused(lambda: make_payment(order, kind="refund", method="cash", related_payment=reversal))
    refused(lambda: make_payment(order, kind="reinstatement", method="cash", related_payment=own))
    assert make_payment(order, kind="reinstatement", method="cash", related_payment=reversal).pk


@pytest.mark.parametrize(
    "column", ["delivery_method = 'pickup'", "email = 'other@example.test'", "payment_option = 'B'"]
)
def test_contact_delivery_and_option_are_frozen(order, column):
    refused_sql(f"UPDATE orders_order SET {column} WHERE id = %s", [order.pk])  # noqa: S608


def test_payment_option_may_only_go_to_c_while_new(order):
    refused_sql("UPDATE orders_order SET payment_option = 'B' WHERE id = %s", [order.pk])
    refused_sql(
        "UPDATE orders_order SET payment_option = 'C', status = 'confirmed' WHERE id = %s",
        [order.pk],
    )
    Order.objects.filter(pk=order.pk).update(payment_option="C")
    refused_sql("UPDATE orders_order SET payment_option = 'B' WHERE id = %s", [order.pk])
    Order.objects.filter(pk=order.pk).update(status="confirmed")
    refused_sql("UPDATE orders_order SET payment_option = 'A' WHERE id = %s", [order.pk])


def test_the_owner_user_link_is_not_frozen(order, customer):
    Order.objects.filter(pk=order.pk).update(user=customer)  # plan-007 links guest orders later
    order.refresh_from_db()
    assert order.user_id == customer.pk


def test_coupon_code_is_frozen_and_a_discount_needs_a_code():
    o = make_order(coupon_discount=D("5.00"), coupon_code="TEN")
    refused_sql("UPDATE orders_order SET coupon_code = 'OTHER' WHERE id = %s", [o.pk])
    refused_sql("UPDATE orders_order SET coupon_code = '' WHERE id = %s", [o.pk])
    plain = make_order()
    refused_sql("UPDATE orders_order SET coupon_code = 'TEN' WHERE id = %s", [plain.pk])
    refused(lambda: make_order(coupon_discount=D("1.00"), coupon_code=""))
    free_ship = make_order(coupon_code="FREESHIP")  # a code with no discount is fine (K8)
    assert free_ship.coupon_discount == 0
