"""request_cancellation (plan-007 F12, R12; T35). The 5/h rate limit lives in the view."""

import pytest

from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email
from apps.orders.errors import ValidationFailed
from apps.orders.models import OrderEvent
from apps.orders.services.cancel_request import (
    CancelNotAllowed,
    OrderNotFound,
    request_cancellation,
)
from apps.orders.tests.factories import make_order
from apps.orders.tests.svc import make_customer

pytestmark = pytest.mark.django_db


@pytest.fixture
def mine():
    user = make_customer()
    return user, make_order(user=user, email=user.email, name="Maria Rossi", language="en")


def test_records_the_request_without_changing_the_status(mine, owner, staff):
    user, order = mine
    result = request_cancellation(order_id=order.pk, customer=user, reason="  Changed   my mind ")
    assert result.already is False
    order.refresh_from_db()
    assert order.status == "new"
    assert order.cancel_requested_at is not None
    assert order.cancel_request_reason == "Changed my mind"
    event = OrderEvent.objects.get(order=order, type="cancel_requested")
    assert event.data == {"has_reason": True} and event.reason == ""
    assert event.user_id == user.pk


def test_staff_alert_has_no_personal_data(mine, owner, staff):
    user, order = mine
    request_cancellation(order_id=order.pk, customer=user, reason="secret reason")
    rows = NotificationOutbox.objects.filter(dedupe_key__startswith=f"cancel_req:{order.pk}-")
    assert rows.count() == 2
    for row in rows:
        blob = str(row.context)
        assert order.number in blob
        for pii in (user.email, "Maria", "secret reason"):
            assert pii not in blob


def test_ack_mail_is_sent_in_the_customer_language_even_for_an_unpaid_a_order(mine):
    user, order = mine
    assert order.payment_option == "A" and order.confirmed_at is None
    request_cancellation(order_id=order.pk, customer=user)
    mail = NotificationOutbox.objects.get(template="order_cancel_requested")
    assert mail.to_address == user.email and mail.language == "en"
    rendered = render_email(mail.template, mail.context, mail.language)
    assert order.number in rendered.subject and "cancel" in rendered.text.lower()


def test_repeat_is_idempotent(mine):
    user, order = mine
    request_cancellation(order_id=order.pk, customer=user, reason="a")
    again = request_cancellation(order_id=order.pk, customer=user, reason="b")
    assert again.already is True
    order.refresh_from_db()
    assert order.cancel_request_reason == "a"
    assert OrderEvent.objects.filter(order=order, type="cancel_requested").count() == 1
    assert NotificationOutbox.objects.filter(template="order_cancel_requested").count() == 1


def test_another_user_or_a_missing_order_is_not_found(mine):
    _, order = mine
    with pytest.raises(OrderNotFound):
        request_cancellation(order_id=order.pk, customer=make_customer())
    with pytest.raises(OrderNotFound):
        request_cancellation(order_id=order.pk + 999, customer=mine[0])
    order.refresh_from_db()
    assert order.cancel_requested_at is None


def test_guest_order_is_not_found_for_a_customer():
    order = make_order()
    with pytest.raises(OrderNotFound):
        request_cancellation(order_id=order.pk, customer=make_customer())


@pytest.mark.parametrize("status", ["shipped", "delivered", "cancelled", "expired"])
def test_only_new_or_confirmed_can_be_cancelled(status):
    user = make_customer()
    order = make_order(user=user, status=status)
    with pytest.raises(CancelNotAllowed):
        request_cancellation(order_id=order.pk, customer=user)
    order.refresh_from_db()
    assert order.status == status and order.cancel_requested_at is None


def test_confirmed_is_allowed():
    user = make_customer()
    order = make_order(user=user, status="confirmed")
    request_cancellation(order_id=order.pk, customer=user)
    order.refresh_from_db()
    assert order.status == "confirmed" and order.cancel_requested_at is not None


def test_reason_over_300_chars_is_a_validation_error(mine):
    user, order = mine
    with pytest.raises(ValidationFailed) as exc:
        request_cancellation(order_id=order.pk, customer=user, reason="x" * 301)
    assert "reason" in exc.value.errors
    order.refresh_from_db()
    assert order.cancel_requested_at is None


def test_inactive_customer_is_refused(mine):
    user, order = mine
    type(user).objects.filter(pk=user.pk).update(is_active=False)
    with pytest.raises(OrderNotFound):
        request_cancellation(order_id=order.pk, customer=user)
