"""Fix round 1 (FX1): in-flight guards on credit and deliver, owner-action guards under the lock,
clear-review guard, the bulk in-flight hook and the order activity block."""

from decimal import Decimal
from unittest import mock

import pytest

from apps.orders import hooks, owner_selectors
from apps.orders.errors import PaymentInFlight, StaleOrder
from apps.orders.models import Order, OrderStatus
from apps.orders.pin import pin_for
from apps.orders.selectors import latest_flag_event_id
from apps.orders.services import ledger, lifecycle, review
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import confirmed_c, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def corder(owner, staff, variant) -> Order:
    stock_up(owner, variant, 20)
    return confirmed_c(owner, staff, variant)  # pickup, total 50.00


def busy():
    return mock.patch.object(hooks, "fire_has_payment_in_flight", return_value=True)


def fresh(order: Order) -> Order:
    return Order.objects.get(pk=order.pk)


# --- in flight -----------------------------------------------------------------------------------
def test_a_credit_is_refused_while_a_payment_is_in_flight(corder, owner):
    args = panel(corder)
    with busy(), pytest.raises(PaymentInFlight):
        ledger.record_credit(corder, amount=D("5"), reason="x", actor=owner, **args)
    ledger.record_credit(corder, amount=D("5"), reason="x", actor=owner, **args)  # key not spent


def test_deliver_is_refused_while_a_payment_is_in_flight(corder, staff):
    ledger.record_staff_payment(corder, method="cash", amount=D("50"), actor=staff)
    lifecycle.ready(corder, actor=staff)
    pin = pin_for(corder.pk, fresh(corder).pin_version)
    with busy(), pytest.raises(PaymentInFlight):
        lifecycle.deliver(corder, actor=staff, pin=pin)
    assert fresh(corder).status == OrderStatus.READY_FOR_PICKUP
    assert lifecycle.deliver(corder, actor=staff, pin=pin).status == OrderStatus.DELIVERED


# --- reset_pin -----------------------------------------------------------------------------------
def test_reset_pin_with_a_stale_version_changes_nothing(corder, owner):
    version = corder.pin_version
    lifecycle.reset_pin(corder, actor=owner, reason="x", expected_pin_version=version)
    with pytest.raises(StaleOrder):  # the same POST twice
        lifecycle.reset_pin(corder, actor=owner, reason="x", expected_pin_version=version)
    assert fresh(corder).pin_version == version + 1


def test_reset_pin_without_the_guard_still_works(corder, owner):
    lifecycle.reset_pin(corder, actor=owner, reason="x")
    assert fresh(corder).pin_version == corder.pin_version + 1


# --- status / paid guards ------------------------------------------------------------------------
def test_start_cancel_expected_status_and_paid(corder, owner, staff):
    with pytest.raises(StaleOrder):
        lifecycle.start_cancel(corder, actor=owner, reason="x", expected_status="new")
    ledger.record_staff_payment(corder, method="cash", amount=D("10"), actor=staff)
    with pytest.raises(StaleOrder):  # it looked unpaid
        lifecycle.start_cancel(corder, actor=owner, reason="x", expected_paid=D("0"))
    assert fresh(corder).status == OrderStatus.CONFIRMED
    done = lifecycle.start_cancel(
        corder, actor=owner, reason="x", expected_status="confirmed", expected_paid=D("10")
    )
    assert done.status == OrderStatus.CANCELLING


def test_start_cancel_unpaid_passes_the_unpaid_guard(corder, owner):
    done = lifecycle.start_cancel(corder, actor=owner, reason="x", expected_paid=D("0"))
    assert done.status == OrderStatus.CANCELLED


def test_refuse_delivery_expected_guards(corder, owner, staff):
    lifecycle.ready(corder, actor=staff)
    ledger.record_staff_payment(corder, method="cash", amount=D("10"), actor=staff)
    with pytest.raises(StaleOrder):
        lifecycle.refuse_delivery(corder, actor=owner, reason="x", expected_paid=D("0"))
    with pytest.raises(StaleOrder):
        lifecycle.refuse_delivery(corder, actor=owner, reason="x", expected_status="shipped")
    assert fresh(corder).status == OrderStatus.READY_FOR_PICKUP
    done = lifecycle.refuse_delivery(
        corder, actor=owner, reason="x", expected_status="ready_for_pickup", expected_paid=D("10")
    )
    assert done.status == OrderStatus.DELIVERY_REFUSED


def test_abort_cancel_expected_guards(corder, owner, staff):
    ledger.record_staff_payment(corder, method="cash", amount=D("10"), actor=staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    with pytest.raises(StaleOrder):
        lifecycle.abort_cancel(corder, actor=owner, reason="x", expected_status="confirmed")
    with pytest.raises(StaleOrder):
        lifecycle.abort_cancel(corder, actor=owner, reason="x", expected_paid=D("0"))
    done = lifecycle.abort_cancel(
        corder, actor=owner, reason="x", expected_status="cancelling", expected_paid=D("10")
    )
    assert done.status == OrderStatus.CONFIRMED


def test_switch_to_c_expected_guards(owner, staff, variant):
    from apps.orders.tests.svc import make_customer, place

    stock_up(owner, variant, 20)
    order = place((variant, 1), option="A", delivery="pickup", user=make_customer()).order
    with pytest.raises(StaleOrder):
        lifecycle.switch_to_c(order, actor=owner, reason="x", expected_status="confirmed")
    with pytest.raises(StaleOrder):
        lifecycle.switch_to_c(order, actor=owner, reason="x", expected_paid=D("5"))
    assert (
        lifecycle.switch_to_c(order, actor=owner, reason="x", expected_status="new").payment_option
        == "C"
    )


# --- clear_review --------------------------------------------------------------------------------
def test_clear_review_refuses_another_flag_than_the_one_seen(corder, owner):
    review.flag_review(corder, "credit_capped")
    seen = latest_flag_event_id(corder)
    review.clear_review(corder, actor=owner, reason="ok", expected_flag_event_id=seen)
    assert not fresh(corder).needs_review
    review.flag_review(corder, "credit_capped")  # the same code again: a new flag
    assert latest_flag_event_id(corder) != seen
    with pytest.raises(StaleOrder):
        review.clear_review(corder, actor=owner, reason="ok", expected_flag_event_id=seen)
    assert fresh(corder).needs_review
    review.clear_review(
        corder, actor=owner, reason="ok", expected_flag_event_id=latest_flag_event_id(corder)
    )
    assert not fresh(corder).needs_review


# --- order_activity ------------------------------------------------------------------------------
def test_order_activity_is_newest_first_with_actor_name_and_note(corder, owner):
    lifecycle.start_cancel(corder, actor=owner, reason="x", note="called her")
    rows = owner_selectors.order_activity(corder.pk)
    assert rows[0].action == "order.cancelling" and rows[0].note == "called her"
    assert rows[0].actor_name == (owner.full_name or owner.username or owner.email)
    assert [r.at for r in rows] == sorted((r.at for r in rows), reverse=True)
    assert owner_selectors.order_activity(corder.pk, limit=1) == rows[:1]


def test_order_activity_names_the_actor_by_email_without_a_name_or_username(corder, staff):
    from apps.accounts.models import User
    from apps.audit.models import ActivityLog

    User.objects.filter(pk=staff.pk).update(full_name="", username=None)
    ActivityLog.objects.create(
        actor_id=staff.pk, action="order.x", object_type="orders.order", object_id=str(corder.pk)
    )
    assert owner_selectors.order_activity(corder.pk)[0].actor_name == staff.email


def test_order_activity_is_one_query(corder, owner, django_assert_num_queries):
    lifecycle.reset_pin(corder, actor=owner, reason="x")
    with django_assert_num_queries(1):
        owner_selectors.order_activity(corder.pk)
