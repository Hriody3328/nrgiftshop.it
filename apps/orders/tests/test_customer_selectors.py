"""customer_orders / owner_extras / receipt_view (plan-007 F10, F11, F14, R20; T36)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.orders.customer_selectors import customer_orders, owner_extras, receipt_view
from apps.orders.models import OrderCredit
from apps.orders.tests.factories import make_line, make_order, make_payment
from apps.orders.tests.svc import make_customer

pytestmark = pytest.mark.django_db
D = Decimal


def orders_for(user, n, variant, *, offset=0):
    made = []
    for i in range(n):
        o = make_order(user=user, email=user.email)
        make_line(o, variant, qty=2)
        make_line(o, variant, qty=1)
        type(o).objects.filter(pk=o.pk).update(
            created_at=timezone.now() - timedelta(minutes=offset + n - i)
        )
        made.append(o)
    return made


def test_own_orders_only_newest_first_ten_per_page(variant):
    me, other = make_customer(), make_customer()
    mine = orders_for(me, 12, variant)
    orders_for(other, 3, variant)
    p1 = customer_orders(me.pk, 1)
    p2 = customer_orders(me.pk, 2)
    assert (len(p1.rows), len(p2.rows), p1.num_pages, p1.total) == (10, 2, 2, 12)
    assert p1.has_next and not p1.has_previous and p2.has_previous and not p2.has_next
    numbers = [r.number for r in p1.rows + p2.rows]
    assert numbers == [o.number for o in reversed(mine)]
    assert p1.rows[0].items == 3


def test_page_out_of_range_has_no_rows(variant):
    me = make_customer()
    orders_for(me, 2, variant)
    assert customer_orders(me.pk, 5).out_of_range
    assert not customer_orders(me.pk, 1).out_of_range
    empty = customer_orders(make_customer().pk, 1)
    assert empty.rows == [] and not empty.out_of_range


def test_query_count_is_fixed(variant):
    few, many = make_customer(), make_customer()
    orders_for(few, 3, variant)
    orders_for(many, 10, variant)
    counts = []
    for user in (few, many):
        with CaptureQueriesContext(connection) as ctx:
            customer_orders(user.pk, 1)
        counts.append(len(ctx))
    assert counts[0] == counts[1] <= 4


def test_payment_badge(variant):
    me = make_customer()
    unpaid, deposit, paid = orders_for(me, 3, variant)
    make_payment(deposit, amount=D("10.00"))
    make_payment(paid, amount=D("55.90"))
    badges = {r.number: r.payment_badge for r in customer_orders(me.pk).rows}
    assert badges == {
        unpaid.number: "unpaid",
        deposit.number: "deposit",
        paid.number: "paid",
    }


def test_owner_extras_only_for_the_owner():
    me = make_customer()
    order = make_order(user=me, email=me.email, addr_street="Via Roma 1", addr_city="Firenze")
    assert owner_extras(order, make_customer().pk) is None
    assert owner_extras(make_order(), me.pk) is None
    extras = owner_extras(order, me.pk)
    assert extras is not None
    assert extras.address["street"] == "Via Roma 1"
    assert extras.contact["email"] == me.email
    assert extras.can_request_cancel and extras.cancel_requested_at is None


def test_owner_extras_payments_hide_internal_columns():
    me = make_customer()
    order = make_order(user=me, email=me.email)
    make_payment(order, amount=D("10.00"), reference="SECRET-REF", note="staff note")
    OrderCredit.objects.create(order=order, amount=D("2.00"), reason="why")
    extras = owner_extras(order, me.pk)
    assert extras is not None
    assert extras.credit_total == D("2.00")
    (row,) = extras.payments
    assert set(row) == {"kind", "method", "amount", "created_at"}
    assert "SECRET-REF" not in str(extras) and "staff note" not in str(extras)


def test_can_request_cancel_rules():
    me = make_customer()
    shipped = make_order(user=me, status="shipped")
    assert not owner_extras(shipped, me.pk).can_request_cancel
    asked = make_order(user=me, cancel_requested_at=timezone.now())
    extras = owner_extras(asked, me.pk)
    assert not extras.can_request_cancel and extras.cancel_requested_at is not None


def test_pickup_order_has_no_address():
    me = make_customer()
    order = make_order(user=me, delivery_method="pickup", shipping_fee=D("0.00"))
    assert owner_extras(order, me.pk).address == {}


def test_receipt_view_has_lines_totals_and_no_internal_data(variant):
    me = make_customer()
    order = make_order(user=me, email=me.email)
    make_line(order, variant, qty=2, gift_note="to Anna")
    make_payment(order, amount=D("10.00"), reference="SECRET-REF")
    view = receipt_view(order)
    assert view["number"] == order.number and view["total"] == order.total
    assert view["lines"][0]["qty"] == 2 and view["lines"][0]["line_total"] == D("50.00")
    assert view["balance"] == order.total - D("10.00")
    text = str(view)
    for hidden in ("SECRET-REF", "to Anna", "cost", "profit", "paypal"):
        assert hidden not in text
