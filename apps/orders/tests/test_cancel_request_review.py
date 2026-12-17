"""Approve and decline a customer cancel request (plan-008 T10, T11)."""

from decimal import Decimal
from unittest import mock

import pytest

from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email
from apps.orders.errors import Overpaid, PermissionDeniedError, TransitionRefused, ValidationFailed
from apps.orders.models import CancelRequestOutcome, Order, OrderEvent
from apps.orders.selectors import CUSTOMER_EVENTS
from apps.orders.services import ledger, lifecycle
from apps.orders.services.cancel_request import (
    CancelNotAllowed,
    decline_cancellation,
    request_cancellation,
)
from apps.orders.tests.svc import confirmed_c, make_customer, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
FIXED = "Cancelled at the customer's request"
SECRET = "my private cancel text"


@pytest.fixture
def corder(owner, staff, variant) -> Order:
    stock_up(owner, variant, 20)
    order = confirmed_c(owner, staff, variant)
    request_cancellation(order_id=order.pk, customer=order.user, reason=SECRET)
    order.refresh_from_db()
    return order


def test_t10_approve_an_unpaid_order(corder, staff):
    lifecycle.start_cancel(corder, actor=staff, reason=FIXED, from_request=True, note="ok by phone")
    corder.refresh_from_db()
    assert corder.status == "cancelled"
    assert corder.cancel_request_closed_at is not None
    assert corder.cancel_request_outcome == CancelRequestOutcome.APPROVED
    assert OrderEvent.objects.filter(order=corder, type="cancel_request_approved").count() == 1
    blob = str(list(OrderEvent.objects.filter(order=corder).values("reason", "data")))
    assert SECRET not in blob
    row = ActivityLog.objects.get(action="order.cancelling", object_id=str(corder.pk))
    assert row.data == {"note": "ok by phone"}


def test_t10_paid_order_staff_refused_request_stays_open_owner_approves(corder, staff, owner):
    ledger.record_staff_payment(corder, method="cash", amount=D("10.00"), actor=staff)
    with pytest.raises(TransitionRefused):
        lifecycle.start_cancel(corder, actor=staff, reason=FIXED, from_request=True)
    corder.refresh_from_db()
    assert corder.status == "confirmed" and corder.cancel_request_closed_at is None
    assert corder.cancel_request_outcome == ""
    lifecycle.start_cancel(corder, actor=owner, reason=FIXED, from_request=True)
    corder.refresh_from_db()
    assert corder.status == "cancelling"
    assert corder.cancel_request_outcome == CancelRequestOutcome.APPROVED


def test_t10_overpaid_flag_survives_the_refusal(corder, staff):
    boom = mock.patch("apps.orders.services.lifecycle.try_finish_cancel", side_effect=Overpaid("x"))
    with boom, pytest.raises(Overpaid):
        lifecycle.start_cancel(corder, actor=staff, reason=FIXED, from_request=True)
    corder.refresh_from_db()
    assert corder.needs_review and corder.review_reason == "overpaid"
    assert corder.status == "confirmed" and corder.cancel_request_closed_at is None


def test_t10_from_request_needs_an_open_request(owner, staff, variant):
    stock_up(owner, variant, 20)
    order = confirmed_c(owner, staff, variant)  # never requested
    with pytest.raises(TransitionRefused):
        lifecycle.start_cancel(order, actor=staff, reason=FIXED, from_request=True)
    order.refresh_from_db()
    assert order.status == "confirmed"


def test_t10_note_is_optional(corder, staff):
    lifecycle.start_cancel(corder, actor=staff, reason=FIXED, from_request=True)
    row = ActivityLog.objects.get(action="order.cancelling", object_id=str(corder.pk))
    assert row.data == {}


# --- decline (T11) --------------------------------------------------------------------------
def test_t11_decline_closes_the_request_and_sends_one_neutral_mail(corder, staff):
    decline_cancellation(corder, actor=staff, reason="Already packed, sorry")
    corder.refresh_from_db()
    assert corder.status == "confirmed"
    assert corder.cancel_request_outcome == CancelRequestOutcome.DECLINED
    assert corder.cancel_request_closed_at is not None
    event = OrderEvent.objects.get(order=corder, type="cancel_request_declined")
    assert event.reason == "Already packed, sorry" and event.user_id == staff.pk
    mail = NotificationOutbox.objects.get(template="order_cancel_declined")
    assert mail.dedupe_key == f"order-{corder.pk}-cancel-declined"
    rendered = render_email(mail.template, mail.context, mail.language)
    assert corder.number in rendered.subject
    assert "Already packed" not in str(mail.context) + rendered.text + rendered.html
    assert SECRET not in str(mail.context) + rendered.text
    assert NotificationOutbox.objects.filter(template="order_cancel_declined").count() == 1


def test_t11_after_a_decline_a_new_request_answers_already(corder, staff):
    decline_cancellation(corder, actor=staff, reason="no")
    again = request_cancellation(order_id=corder.pk, customer=corder.user, reason="again")
    assert again.already is True
    with pytest.raises(CancelNotAllowed):  # closed: nothing left to decline
        decline_cancellation(corder, actor=staff, reason="no")


def test_t11_not_new_or_confirmed_is_refused(corder, staff):
    lifecycle.ready(corder, actor=staff)
    with pytest.raises(CancelNotAllowed):
        decline_cancellation(corder, actor=staff, reason="no")
    corder.refresh_from_db()
    assert corder.cancel_request_outcome == ""


def test_t11_needs_a_request_a_reason_and_staff(owner, staff, variant, corder):
    stock_up(owner, variant, 20)
    other = confirmed_c(owner, staff, variant)
    with pytest.raises(CancelNotAllowed):
        decline_cancellation(other, actor=staff, reason="no")
    with pytest.raises(ValidationFailed):
        decline_cancellation(corder, actor=staff, reason="  ")
    with pytest.raises(PermissionDeniedError):
        decline_cancellation(corder, actor=make_customer(), reason="no")
    assert not NotificationOutbox.objects.filter(template="order_cancel_declined").exists()


def test_t11_declined_event_is_shown_to_the_customer():
    assert "cancel_request_declined" in CUSTOMER_EVENTS
