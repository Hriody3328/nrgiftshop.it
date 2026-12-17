"""The cancel request lifecycle and its mail (plan-008 T10b, T12)."""

from decimal import Decimal

import pytest

from apps.notify.models import NotificationOutbox
from apps.orders.models import CancelRequestOutcome, Order, OrderEvent
from apps.orders.selectors import cancel_request_is_open, open_cancel_request_q
from apps.orders.services import ledger, lifecycle
from apps.orders.services.cancel_request import request_cancellation
from apps.orders.tests.svc import confirmed_c, make_customer, place, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def corder(owner, staff, variant) -> Order:
    stock_up(owner, variant, 20)
    order = confirmed_c(owner, staff, variant)
    request_cancellation(order_id=order.pk, customer=order.user)
    order.refresh_from_db()
    return order


def is_open(order: Order) -> bool:
    return Order.objects.filter(open_cancel_request_q(), pk=order.pk).exists()


def test_t10b_a_plain_cancel_closes_the_request_as_approved(corder, staff):
    assert is_open(corder)
    lifecycle.start_cancel(corder, actor=staff, reason="Cancelled by the shop")
    corder.refresh_from_db()
    assert corder.cancel_request_outcome == CancelRequestOutcome.APPROVED
    assert corder.cancel_request_closed_at is not None
    assert not is_open(corder)


def test_t10b_a_plain_cancel_without_a_request_writes_no_approval(owner, staff, variant):
    stock_up(owner, variant, 20)
    order = confirmed_c(owner, staff, variant)
    lifecycle.start_cancel(order, actor=staff, reason="x")
    order.refresh_from_db()
    assert order.cancel_request_closed_at is None and order.cancel_request_outcome == ""
    assert not OrderEvent.objects.filter(order=order, type="cancel_request_approved").exists()


def test_t10b_leaving_new_or_confirmed_makes_the_request_not_open(corder, staff):
    lifecycle.ready(corder, actor=staff)
    corder.refresh_from_db()
    assert corder.cancel_request_closed_at is None  # no column written
    assert not is_open(corder) and not cancel_request_is_open(corder)


def test_t10b_reject_leaves_the_request_out(owner, staff, variant):
    stock_up(owner, variant, 20)
    buyer = make_customer(verified=True)
    order = place((variant, 2), option="C", delivery="pickup", user=buyer).order
    request_cancellation(order_id=order.pk, customer=buyer)
    assert is_open(order)
    lifecycle.reject(order, actor=staff, reason="no")
    assert not is_open(order)


def test_t10b_abort_cancel_reopens_the_request(corder, staff, owner):
    ledger.record_staff_payment(corder, method="cash", amount=D("10.00"), actor=staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x", from_request=True)
    corder.refresh_from_db()
    assert corder.status == "cancelling" and corder.cancel_request_outcome == "approved"
    lifecycle.abort_cancel(corder, actor=owner, reason="customer changed mind again")
    corder.refresh_from_db()
    assert corder.status == "confirmed"
    assert corder.cancel_request_closed_at is None and corder.cancel_request_outcome == ""
    assert is_open(corder)


def test_t10b_abort_cancel_keeps_a_declined_or_missing_request_alone(owner, staff, variant):
    stock_up(owner, variant, 20)
    order = confirmed_c(owner, staff, variant)
    ledger.record_staff_payment(order, method="cash", amount=D("10.00"), actor=staff)
    lifecycle.start_cancel(order, actor=owner, reason="x")
    lifecycle.abort_cancel(order, actor=owner, reason="y")
    order.refresh_from_db()
    assert order.cancel_requested_at is None and order.cancel_request_outcome == ""


def test_t12_cancelled_mail_for_a_requested_unpaid_a_order(owner, staff, variant):
    stock_up(owner, variant, 20)
    buyer = make_customer()
    order = place((variant, 2), option="A", user=buyer, email=buyer.email).order
    request_cancellation(order_id=order.pk, customer=buyer)
    lifecycle.start_cancel(order, actor=staff, reason="x", from_request=True)
    mail = NotificationOutbox.objects.get(template="order_cancelled")
    assert mail.to_address == buyer.email


def test_t12_an_unrequested_unpaid_a_order_stays_silent(owner, staff, variant):
    stock_up(owner, variant, 20)
    order = place((variant, 2), option="A").order
    lifecycle.start_cancel(order, actor=staff, reason="x")
    assert not NotificationOutbox.objects.filter(template="order_cancelled").exists()
