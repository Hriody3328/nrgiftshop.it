"""T01: `annotate_balance` and `balances` equal `balance()` on a table of ledgers."""

from decimal import Decimal

import pytest
from django.utils import timezone

from apps.orders.models import Order, OrderCredit
from apps.orders.selectors import (
    annotate_balance,
    balance,
    balances,
    cancel_request_is_open,
    open_cancel_request_q,
)
from apps.orders.tests.factories import make_order, make_payment

pytestmark = pytest.mark.django_db
D = Decimal


def _paypal(order, **kw):
    return make_payment(
        order, method="paypal", paypal_capture_id=kw.pop("cap", "CAP1"), verified_at=timezone.now(),
        **kw,
    )  # fmt: skip


def _ledger_none(order):
    pass


def _ledger_cash(order):
    make_payment(order, amount=D("20.00"))


def _ledger_refund(order):
    make_payment(order, amount=D("30.00"))
    make_payment(order, kind="refund", amount=D("5.00"))


def _ledger_reversal_and_reinstatement(order):
    pay = make_payment(order, amount=D("40.00"))
    rev = make_payment(order, kind="reversal", amount=D("40.00"), related_payment=pay)
    make_payment(order, kind="reinstatement", amount=D("15.00"), related_payment=rev)


def _ledger_credit(order):
    OrderCredit.objects.create(order=order, amount=D("10.00"), reason="goodwill")


def _ledger_mixed(order):
    _paypal(order, amount=D("25.00"))
    make_payment(order, amount=D("10.00"))
    make_payment(order, kind="refund", amount=D("3.00"))
    OrderCredit.objects.create(order=order, amount=D("4.00"), reason="late")
    OrderCredit.objects.create(order=order, amount=D("1.50"), reason="late again")


def _ledger_overpaid(order):
    make_payment(order, amount=order.total)
    make_payment(order, amount=D("9.00"))


LEDGERS = [
    _ledger_none,
    _ledger_cash,
    _ledger_refund,
    _ledger_reversal_and_reinstatement,
    _ledger_credit,
    _ledger_mixed,
    _ledger_overpaid,
]


@pytest.fixture
def table():
    orders = []
    for i, fill in enumerate(LEDGERS):
        order = make_order(email=f"b{i}@example.test")
        fill(order)
        orders.append(order)
    return orders


def test_annotate_balance_equals_balance(table):
    rows = {o.pk: o for o in annotate_balance(Order.objects.filter(pk__in=[o.pk for o in table]))}
    assert len(rows) == len(table)
    for order in table:
        expected = balance(order)
        row = rows[order.pk]
        assert row.paid_sum == expected.paid
        assert row.credit_sum == expected.credits
        assert row.balance_due == expected.balance


def test_balances_equal_balance(table, django_assert_num_queries):
    with django_assert_num_queries(2):
        got = balances(table)
    assert set(got) == {o.pk for o in table}
    for order in table:
        assert got[order.pk] == balance(order)


def test_balances_of_nothing_is_empty_and_free(django_assert_num_queries):
    with django_assert_num_queries(0):
        assert balances([]) == {}


def test_annotate_balance_is_one_query(table, django_assert_num_queries):
    with django_assert_num_queries(1):
        list(annotate_balance(Order.objects.all()))


def test_open_cancel_request_python_and_sql_agree():
    now = timezone.now()
    closed = {
        "cancel_requested_at": now,
        "cancel_request_closed_at": now,
        "cancel_request_outcome": "declined",
    }
    cases = [
        ({}, False),
        ({"cancel_requested_at": now}, True),
        ({"cancel_requested_at": now, "status": "confirmed"}, True),
        ({"cancel_requested_at": now, "status": "shipped"}, False),
        (closed, False),
    ]
    for kw, is_open in cases:
        order = make_order(**kw)
        assert cancel_request_is_open(order) is is_open
        assert Order.objects.filter(open_cancel_request_q(), pk=order.pk).exists() is is_open
