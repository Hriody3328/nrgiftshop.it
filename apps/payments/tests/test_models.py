"""WP2: the DB constraints hold on PostgreSQL (S6, S9), the admin is read-only (T24), and the
two hooks `apps.orders` calls (in-flight, void) behave."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.contrib import admin
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from django.utils import timezone

from apps.orders import hooks as orders_hooks
from apps.orders.tests.factories import make_order, make_payment
from apps.payments import hooks
from apps.payments.models import (
    PaymentAttempt,
    PayPalCheck,
    PayPalWebhookEvent,
    RefundAttempt,
)

pytestmark = pytest.mark.django_db
D = Decimal


def make_attempt(order, **kw: Any) -> PaymentAttempt:
    seq = kw.pop("seq", PaymentAttempt.objects.filter(order=order).count() + 1)
    values = {
        "order": order,
        "purpose": "full",
        "amount": D("10.00"),
        "seq": seq,
        "invoice_id": f"{order.number}-{seq}",
        "expires_at": timezone.now() + timedelta(minutes=60),
    }
    values.update(kw)
    return PaymentAttempt.objects.create(**values)


def make_refund(order, capture, **kw: Any) -> RefundAttempt:
    values = {"order": order, "capture": capture, "amount": D("5.00"), "reason": "cancel"}
    values.update(kw)
    return RefundAttempt.objects.create(**values)


def _refused(**kw: Any) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        make_attempt(**kw)


def test_defaults_and_str():
    attempt = make_attempt(make_order())
    assert attempt.status == "created"
    assert attempt.currency == "EUR"
    assert str(attempt).endswith("created")


def test_one_open_attempt_per_order():
    order = make_order()
    make_attempt(order)
    for status in ("created", "capturing", "pending"):
        _refused(order=order, seq=2, invoice_id="x-2", status=status)


def test_closed_attempts_do_not_block_a_new_open_one():
    order = make_order()
    make_attempt(order, status="declined")
    make_attempt(order, status="voided")
    make_attempt(order)  # a third, open one is fine
    other = make_order()
    make_attempt(other)  # another order has its own slot
    assert PaymentAttempt.objects.filter(order=order).count() == 3


def test_captured_needs_a_payment():
    order = make_order()
    _refused(order=order, status="captured")
    payment = make_payment(
        order, method="paypal", paypal_capture_id="CAP1", verified_at=timezone.now()
    )
    attempt = make_attempt(order, status="captured", payment=payment)
    assert attempt.payment_id == payment.id


def test_payment_is_linked_to_one_attempt_only():
    order = make_order()
    payment = make_payment(
        order, method="paypal", paypal_capture_id="CAP1", verified_at=timezone.now()
    )
    make_attempt(order, status="captured", payment=payment)
    _refused(order=order, seq=2, invoice_id="x-2", status="captured", payment=payment)


def test_currency_must_be_eur():
    _refused(order=make_order(), currency="USD")


@pytest.mark.parametrize("amount", [D("0.00"), D("-1.00"), D("100000000.00")])
def test_attempt_amount_must_be_positive_and_bounded(amount):
    with pytest.raises((IntegrityError, Exception)), transaction.atomic():
        make_attempt(make_order(), amount=amount)


def test_choices_are_enforced_by_check():
    order = make_order()
    _refused(order=order, status="bogus")
    _refused(order=order, purpose="bogus")


def test_attempt_ids_are_unique():
    order = make_order()
    first = make_attempt(order, status="declined", paypal_order_id="PP1")
    _refused(order=order, seq=2, invoice_id="b", paypal_order_id="PP1")
    _refused(order=order, seq=2, invoice_id=first.invoice_id)
    _refused(order=order, seq=2, invoice_id="c", public_id=first.public_id)
    _refused(order=order, seq=1, invoice_id="d")  # (order, seq) unique


def test_refund_completed_needs_a_payment():
    order = make_order()
    capture = make_payment(
        order, method="paypal", paypal_capture_id="CAP1", verified_at=timezone.now()
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        make_refund(order, capture, status="completed")
    refund_row = make_payment(
        order, kind="refund", method="paypal", paypal_refund_id="REF1", related_payment=capture
    )
    refund = make_refund(order, capture, status="completed", payment=refund_row)
    assert refund.payment_id == refund_row.id


def test_refund_checks_and_unique_ids():
    order = make_order()
    capture = make_payment(
        order, method="paypal", paypal_capture_id="CAP1", verified_at=timezone.now()
    )
    make_refund(order, capture, paypal_refund_id="REF1")
    for bad in (
        {"amount": D("0.00")},
        {"reason": "bogus"},
        {"status": "bogus"},
        {"paypal_refund_id": "REF1"},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            make_refund(order, capture, **bad)


def test_webhook_event_id_is_unique_and_bodies_are_nullable():
    PayPalWebhookEvent.objects.create(event_id="WH-1", event_type="PAYMENT.CAPTURE.COMPLETED")
    with pytest.raises(IntegrityError), transaction.atomic():
        PayPalWebhookEvent.objects.create(event_id="WH-1", event_type="x")
    event = PayPalWebhookEvent.objects.create(
        event_id="WH-2", event_type="x", raw_body=b"{}", headers={"a": "b"}
    )
    event.raw_body = None
    event.headers = None
    event.save()
    with pytest.raises(IntegrityError), transaction.atomic():
        PayPalWebhookEvent.objects.create(event_id="WH-3", event_type="x", status="bogus")


@pytest.mark.parametrize("model", [PaymentAttempt, RefundAttempt, PayPalWebhookEvent, PayPalCheck])
def test_admin_is_read_only(model):
    """T24."""
    model_admin = admin.site._registry[model]
    request = RequestFactory().get("/")
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_delete_permission(request) is False


def test_orders_hooks_are_registered():
    assert hooks.has_payment_in_flight in orders_hooks._in_flight
    assert hooks.void_open_attempts in orders_hooks._void
    assert orders_hooks.has_in_flight_handlers()


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("created", False),
        ("capturing", True),
        ("pending", True),
        ("captured", False),
        ("declined", False),
    ],
)
def test_has_payment_in_flight_for_attempts(status, expected):
    order = make_order()
    payment = (
        make_payment(order, method="paypal", paypal_capture_id="CAP1", verified_at=timezone.now())
        if status == "captured"
        else None
    )
    make_attempt(order, status=status, payment=payment)
    assert hooks.has_payment_in_flight(order) is expected
    assert hooks.has_payment_in_flight(make_order()) is False


@pytest.mark.parametrize(("status", "expected"), [("pending", True), ("failed", False)])
def test_has_payment_in_flight_for_refunds(status, expected):
    order = make_order()
    capture = make_payment(
        order, method="paypal", paypal_capture_id="CAP1", verified_at=timezone.now()
    )
    make_refund(order, capture, status=status)
    assert hooks.has_payment_in_flight(order) is expected


def test_void_open_attempts_voids_only_created_ones_of_that_order():
    order, other = make_order(), make_order()
    created = make_attempt(order)
    capturing = make_attempt(make_order(), status="capturing")
    other_created = make_attempt(other)
    hooks.void_open_attempts(order, "x" * 150)
    created.refresh_from_db()
    assert created.status == "voided"
    assert created.status_reason == "x" * 100
    assert created.finished_at is not None
    capturing.refresh_from_db()
    other_created.refresh_from_db()
    assert capturing.status == "capturing"
    assert other_created.status == "created"
