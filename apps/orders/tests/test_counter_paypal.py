"""plan-024 WP1: a counter sale held for a PayPal QR: hold, completion, switch, cancel, expiry,
new QR, the late guard, the waiting-sale guard, a failed completion and the review paths."""

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest import mock
from uuid import uuid4

import pytest
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts.privacy import Subject
from apps.notify.models import NotificationOutbox
from apps.orders import actions, customer_list_selectors, customer_selectors, portal_selectors
from apps.orders.errors import (
    PaymentInFlight,
    PaymentRefused,
    PermissionDeniedError,
    PriceChanged,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderCost, OrderEvent, OrderLineCost, Payment
from apps.orders.pricing import QuoteItem
from apps.orders.pricing_providers import (
    isolated_registry,
    register_facts_loader,
    register_provider,
)
from apps.orders.privacy import OrdersSection
from apps.orders.selectors import balance
from apps.orders.services import counter_paypal, lifecycle, pay_token, review
from apps.orders.services.counter import CounterContact, CounterPayment, place_counter_sale
from apps.orders.services.counter_paypal import HoldRefused, SaleWaiting
from apps.orders.services.expiry import expire_due
from apps.orders.tests.counter_paypal_helpers import PayPalHooks, capture, hold, payments
from apps.orders.tests.pricing_helpers import FakeCoupon
from apps.orders.tests.svc import assert_stock_ok, make_customer, place, stock_up
from apps.orders.transitions import try_auto_confirm
from apps.stock.models import VariantStock
from apps.stock.services.locks import lock_stock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


@pytest.fixture(autouse=True)
def paypal():
    stand_in = PayPalHooks()
    yield stand_in
    stand_in.close()


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 20)
    return variant


@pytest.fixture
def coupon():
    with isolated_registry():
        provider = FakeCoupon()
        register_provider("coupon", provider)
        register_facts_loader("coupon", provider.loader)
        yield provider


def stock(variant) -> tuple[int, int]:
    row = VariantStock.objects.get(variant=variant)
    return row.on_hand, row.reserved


def fresh(order: Order) -> Order:
    return Order.objects.get(pk=order.pk)


def set_order(order: Order, **fields) -> Order:
    Order.objects.filter(pk=order.pk).update(**fields)
    return fresh(order)


def events(order: Order) -> list[str]:
    return list(
        OrderEvent.objects.filter(order=order).order_by("id").values_list("type", flat=True)
    )


def calls(provider: FakeCoupon) -> list[str]:
    return [c[0] for c in provider.calls]


# --- hold --------------------------------------------------------------------------------------
def test_a_hold_reserves_stock_and_coupon_without_money_or_cost(stocked, staff, coupon):
    before = timezone.now()
    order = hold(staff, (stocked, 2), coupon_code="ten")
    assert (order.status, order.channel, order.payment_option) == ("new", "store", "A")
    assert order.created_by == staff and order.delivered_at is None and order.total == D("45.00")
    assert timedelta(minutes=15) <= order.expires_at - before <= timedelta(minutes=15, seconds=30)
    assert not Payment.objects.exists() and not OrderCost.objects.exists()
    assert not OrderLineCost.objects.exists()
    assert stock(stocked) == (20, 2)
    assert calls(coupon) == ["reserve"]
    assert events(order) == ["counter_paypal_started"]
    assert_stock_ok()


def test_a_hold_has_the_refusals_of_a_counter_sale(stocked, staff, customer):
    with pytest.raises(PermissionDeniedError):
        hold(customer, (stocked, 1))
    with pytest.raises(Exception, match="Not enough free stock"):
        hold(staff, (stocked, 21))
    with pytest.raises(PriceChanged):
        hold(staff, (stocked, 1), expected_total=D("1.00"))
    assert not Order.objects.exists() and stock(stocked) == (20, 0)


def test_held_units_cannot_be_sold_again(owner, staff, variant):
    stock_up(owner, variant, 2)
    hold(staff, (variant, 2))
    with pytest.raises(Exception, match="Not enough"):
        place_counter_sale([QuoteItem(variant.pk, 1)], CounterPayment("cash"), actor=owner)
    assert stock(variant) == (2, 2)


# --- completion --------------------------------------------------------------------------------
def test_a_verified_capture_delivers_the_sale_once(stocked, staff, coupon, paypal):
    order = hold(staff, (stocked, 2), coupon_code="ten")
    capture(order)
    done = fresh(order)
    assert done.status == "delivered" and done.delivered_at is not None
    assert done.expires_at is None and not done.needs_review
    assert stock(stocked) == (18, 0)
    assert OrderCost.objects.filter(order=done).count() == 1
    assert OrderLineCost.objects.get(order_line__order=done).cost_total == D("10.00")
    assert payments(done) == [("payment", "paypal")] and balance(done).balance == 0
    assert "counter_paypal_done" in events(done) and "delivered" not in events(done)
    assert (done.pk, "delivered") in paypal.voided
    with transaction.atomic():
        counter_paypal.complete_if_paid(done)  # a repeated hook does nothing
    assert calls(coupon) == ["reserve", "consume"] and stock(stocked) == (18, 0)
    assert_stock_ok()


def test_a_part_payment_does_not_deliver_and_a_store_sale_is_never_auto_confirmed(stocked, staff):
    order = hold(staff, (stocked, 2))
    capture(order, "10.00")
    order = fresh(order)
    assert order.status == "new" and not order.needs_review and stock(stocked) == (20, 2)
    other = set_order(hold(staff, (stocked, 1), other_customer=True), needs_review=True)
    capture(other)
    other = set_order(other, needs_review=False)
    assert try_auto_confirm(other) is False and fresh(other).status == "new"


def test_a_flagged_sale_is_not_delivered(stocked, staff):
    order = hold(staff, (stocked, 2))
    review.flag_review(order, "paypal_capture: custom_id_differs")
    capture(order)
    assert fresh(order).status == "new" and stock(stocked) == (20, 2)


@pytest.mark.parametrize(("minutes", "status"), [(9, "delivered"), (11, "new")])
def test_money_confirmed_late_is_left_to_the_owner_after_ten_minutes(
    stocked, staff, minutes, status
):
    order = hold(staff, (stocked, 2))
    set_order(order, expires_at=timezone.now() - timedelta(minutes=minutes))
    capture(order)
    order = fresh(order)
    assert order.status == status
    assert payments(order) == [("payment", "paypal")]
    if status == "new":
        assert order.needs_review and order.review_reason == "store_paid_late"
        assert NotificationOutbox.objects.filter(context__message__icontains="paid_late").exists()
        assert stock(stocked) == (20, 2)


@pytest.mark.parametrize("ended", ["expired", "cancelled"])
def test_money_after_the_sale_ended_keeps_its_flag_until_refunded(stocked, staff, owner, ended):
    order = hold(staff, (stocked, 2))
    if ended == "expired":
        expire_due(now=timezone.now() + timedelta(minutes=16))
    else:
        counter_paypal.cancel_held(order, actor=staff)
    capture(order)
    review.flag_review(order, "paypal_capture: order_not_payable")  # what the gate does
    order = fresh(order)
    assert order.status == ended and payments(order) and stock(stocked) == (20, 0)
    with pytest.raises(TransitionRefused, match="Refund it"):
        review.clear_review(order, actor=owner, reason="seen")
    assert fresh(order).needs_review
    state = actions.action_state(
        order, role="owner", bal=balance(order), in_flight=False, request_open=False,
        manual_confirm=True,
    )  # fmt: skip
    assert actions.needs_owner_correction(state) and not actions.available_actions(state)
    assert [r.state for r in portal_selectors.waiting_counter_sales()] == ["review"]


# --- a failed completion -----------------------------------------------------------------------
def test_a_failed_completion_keeps_the_payment_and_clear_review_completes(
    stocked, staff, owner, coupon
):
    order = hold(staff, (stocked, 2), coupon_code="ten")
    with mock.patch.object(lifecycle, "record_costs", side_effect=RuntimeError("boom")):
        capture(order)
    order = fresh(order)
    assert order.status == "new" and order.delivered_at is None and order.expires_at is not None
    assert order.needs_review and order.review_reason == "store_completion_failed"
    assert payments(order) == [("payment", "paypal")] and stock(stocked) == (20, 2)
    assert "counter_paypal_done" not in events(order)
    assert NotificationOutbox.objects.filter(
        context__message__icontains="completion_failed"
    ).exists()
    with transaction.atomic():  # the stock lock bookkeeping is still usable afterwards
        assert lock_stock([stocked.pk])
    done = review.clear_review(order, actor=owner, reason="goods given")
    assert done.status == "delivered" and not done.needs_review and stock(stocked) == (18, 0)
    assert calls(coupon)[-1] == "consume"
    assert order.events.get(type="review_cleared").reason == "goods given"
    assert_stock_ok()


def test_the_caller_instance_is_refreshed_after_a_failed_completion(stocked, staff):
    order = set_order(hold(staff, (stocked, 2)), needs_review=True)
    capture(order)
    seen = set_order(order, needs_review=False, review_reason="")
    with (
        mock.patch.object(lifecycle, "record_costs", side_effect=RuntimeError("boom")),
        transaction.atomic(),
    ):
        counter_paypal.complete_if_paid(seen)
        assert seen.status == "new" and seen.delivered_at is None and seen.needs_review


# --- review ------------------------------------------------------------------------------------
def test_clear_review_with_nothing_paid_only_clears_and_the_sale_then_expires(
    stocked, staff, owner
):
    order = hold(staff, (stocked, 2))
    review.flag_review(order, "payment_unverified")
    expire_due(now=timezone.now() + timedelta(minutes=16))
    assert fresh(order).status == "new"
    assert review.clear_review(order, actor=owner, reason="checked").status == "new"
    expire_due(now=timezone.now() + timedelta(minutes=16))
    assert fresh(order).status == "expired" and stock(stocked) == (20, 0)


def test_clear_review_with_another_amount_is_refused_and_keeps_the_flag(stocked, staff, owner):
    order = hold(staff, (stocked, 2))
    review.flag_review(order, "paypal_capture: amount_differs")
    capture(order, "49.00")
    with pytest.raises(HoldRefused) as err:
        review.clear_review(order, actor=owner, reason="x")
    assert err.value.code == "amount" and fresh(order).needs_review
    with pytest.raises(PermissionDeniedError):
        counter_paypal.complete_after_review(order, actor=staff)


def test_clear_review_refuses_online_status_rules_are_unchanged(stocked, staff, owner):
    online = place((stocked, 1)).order
    review.flag_review(online, "x")
    assert review.clear_review(online, actor=owner, reason="ok").status == "new"
    with pytest.raises(HoldRefused):
        counter_paypal.complete_after_review(online, actor=owner)


# --- switch ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("method", "reference"), [("cash", ""), ("card_terminal", "R1"), ("bank_transfer", "B1")]
)
def test_switch_to_a_staff_method_delivers_the_same_order(
    stocked, staff, coupon, paypal, method, reference
):
    order = hold(staff, (stocked, 2), coupon_code="ten")
    raw = counter_paypal.renew_hold(order, actor=staff)
    done = counter_paypal.switch_payment(order, method=method, reference=reference, actor=staff)
    assert done.pk == order.pk and done.status == "delivered" and done.number == order.number
    row = Payment.objects.get(order=done)
    assert (row.method, row.amount, row.reference) == (method, D("45.00"), reference)
    assert (order.pk, "counter_switched") in paypal.voided
    assert not pay_token.verify_pay_token(fresh(order), raw)
    assert stock(stocked) == (18, 0) and calls(coupon) == ["reserve", "consume"]
    assert events(done)[-2:] == ["counter_paypal_switched", "counter_paypal_done"]
    assert OrderCost.objects.filter(order=done).count() == 1
    with pytest.raises(HoldRefused) as err:
        counter_paypal.switch_payment(order, method="cash", actor=staff)
    assert err.value.code == "not_waiting" and Payment.objects.filter(order=done).count() == 1
    assert_stock_ok()


def test_switch_refusals_write_nothing(stocked, staff, paypal):
    order = hold(staff, (stocked, 2))
    with pytest.raises(PaymentRefused):
        counter_paypal.switch_payment(order, method="paypal", actor=staff)
    with pytest.raises(ValidationFailed):
        counter_paypal.switch_payment(order, method="card_terminal", actor=staff)
    paypal.busy.add(order.pk)
    with pytest.raises(PaymentInFlight):
        counter_paypal.switch_payment(order, method="cash", actor=staff)
    paypal.busy.clear()
    for fields, code in (
        ({"needs_review": True}, "review"),
        ({"expires_at": timezone.now() - timedelta(seconds=1)}, "expired"),
    ):
        set_order(order, **fields)
        with pytest.raises(HoldRefused) as err:
            counter_paypal.switch_payment(order, method="cash", actor=staff)
        assert err.value.code == code
        set_order(order, needs_review=False, expires_at=timezone.now() + timedelta(minutes=10))
    capture(order, "5.00")
    with pytest.raises(HoldRefused) as err:
        counter_paypal.switch_payment(order, method="cash", actor=staff)
    assert err.value.code == "paid"
    assert fresh(order).status == "new" and stock(stocked) == (20, 2)
    assert Payment.objects.filter(order=order).exclude(method="paypal").count() == 0


def test_nobody_takes_money_for_their_own_sale(stocked, staff, owner):
    order = set_order(hold(owner, (stocked, 1)), user=staff)
    with pytest.raises(PermissionDeniedError):
        counter_paypal.switch_payment(order, method="cash", actor=staff)
    with pytest.raises(PermissionDeniedError):
        counter_paypal.renew_hold(order, actor=staff)


# --- cancel and expiry -------------------------------------------------------------------------
def test_cancel_frees_stock_and_coupon_once(stocked, staff, coupon):
    order = hold(staff, (stocked, 2), coupon_code="ten")
    raw = counter_paypal.renew_hold(order, actor=staff)
    done = counter_paypal.cancel_held(order, actor=staff)
    assert done.status == "cancelled" and balance(done).balance == 0
    assert not pay_token.verify_pay_token(fresh(order), raw)
    with pytest.raises(TransitionRefused):
        counter_paypal.cancel_held(order, actor=staff)
    assert stock(stocked) == (20, 0) and calls(coupon) == ["reserve", "release"]
    assert_stock_ok()


def test_cancel_is_refused_in_flight_and_for_staff_once_money_is_on_it(
    stocked, staff, owner, paypal
):
    order = hold(staff, (stocked, 2))
    paypal.busy.add(order.pk)
    with pytest.raises(PaymentInFlight):
        counter_paypal.cancel_held(order, actor=owner)
    paypal.busy.clear()
    capture(order, "5.00")
    with pytest.raises(TransitionRefused, match="owner"):
        counter_paypal.cancel_held(order, actor=staff)
    assert counter_paypal.cancel_held(order, actor=owner).status == "cancelling"
    assert stock(stocked) == (20, 2)  # freed only after the refund
    online = place((stocked, 1)).order
    with pytest.raises(HoldRefused):
        counter_paypal.cancel_held(online, actor=owner)


def test_expiry_frees_stock_and_coupon_once(stocked, staff, coupon):
    order = hold(staff, (stocked, 2), coupon_code="ten")
    later = timezone.now() + timedelta(minutes=16)
    expire_due(now=later)
    expire_due(now=later)
    assert fresh(order).status == "expired" and balance(fresh(order)).balance == 0
    assert stock(stocked) == (20, 0) and calls(coupon) == ["reserve", "release"]
    assert_stock_ok()


def test_online_only_moves_stay_online_only(stocked, staff, owner):
    order = hold(staff, (stocked, 1))
    with pytest.raises(TransitionRefused):
        lifecycle.switch_to_c(order, actor=owner, reason="x")
    with pytest.raises(TransitionRefused):
        lifecycle.deliver(order, actor=staff)
    counter_paypal.cancel_held(order, actor=staff)
    with pytest.raises(TransitionRefused):
        lifecycle.abort_cancel(order, actor=owner, reason="x")


# --- the QR ------------------------------------------------------------------------------------
def test_a_new_qr_restarts_the_hold_voids_attempts_and_replaces_the_token(stocked, staff, paypal):
    order = hold(staff, (stocked, 2))
    set_order(order, expires_at=timezone.now() + timedelta(minutes=3))
    first = counter_paypal.renew_hold(order, actor=staff, first_only=True)
    row = fresh(order)
    assert row.expires_at - timezone.now() > timedelta(minutes=14)
    assert row.pay_token_expires_at == row.expires_at
    assert pay_token.verify_pay_token(row, first)
    with pytest.raises(HoldRefused) as err:
        counter_paypal.renew_hold(order, actor=staff, first_only=True)
    assert err.value.code == "already_shown"
    paypal.voided.clear()
    second = counter_paypal.renew_hold(order, actor=staff)
    row = fresh(order)
    assert not pay_token.verify_pay_token(row, first) and pay_token.verify_pay_token(row, second)
    assert paypal.voided == [(order.pk, "new_qr")]


def test_a_new_qr_never_goes_past_sixty_minutes(stocked, staff):
    order = hold(staff, (stocked, 2))
    made = timezone.now() - timedelta(minutes=50)
    set_order(order, created_at=made, expires_at=timezone.now() + timedelta(minutes=2))
    counter_paypal.renew_hold(order, actor=staff)
    assert fresh(order).expires_at == made + timedelta(minutes=60)
    set_order(order, created_at=timezone.now() - timedelta(minutes=56))
    with pytest.raises(HoldRefused) as err:
        counter_paypal.renew_hold(order, actor=staff)
    assert err.value.code == "time_limit"


def test_no_qr_for_a_sale_that_cannot_be_paid(stocked, staff, paypal):
    order = hold(staff, (stocked, 2))
    paypal.busy.add(order.pk)
    with pytest.raises(PaymentInFlight):
        counter_paypal.renew_hold(order, actor=staff)
    with pytest.raises(PaymentRefused):
        pay_token.issue_pay_token(order, actor=staff)
    paypal.busy.clear()
    set_order(order, expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(HoldRefused) as err:
        counter_paypal.renew_hold(order, actor=staff)
    assert err.value.code == "expired"
    with pytest.raises(PaymentRefused):
        pay_token.issue_pay_token(order, actor=staff)


# --- the sale key and the waiting sale ---------------------------------------------------------
def test_one_sale_key_across_every_method(stocked, staff):
    key = uuid4().hex
    order = hold(staff, (stocked, 2), sale_key=key)
    again = place_counter_sale(
        [QuoteItem(stocked.pk, 2)], CounterPayment("cash"), actor=staff, sale_key=key
    )
    assert again.replayed and again.order.pk == order.pk
    held = counter_paypal.hold_counter_sale([QuoteItem(stocked.pk, 2)], actor=staff, sale_key=key)
    assert held.replayed and Order.objects.count() == 1 and not Payment.objects.exists()
    other = uuid4().hex
    cash = place_counter_sale(
        [QuoteItem(stocked.pk, 1)],
        CounterPayment("cash"),
        actor=staff,
        sale_key=other,
        other_customer=True,
    )
    held = counter_paypal.hold_counter_sale([QuoteItem(stocked.pk, 1)], actor=staff, sale_key=other)
    assert held.replayed and held.order.pk == cash.order.pk


def test_a_waiting_sale_blocks_a_new_sale_of_the_same_staff_member(stocked, staff, owner):
    order = hold(staff, (stocked, 1))
    assert counter_paypal.waiting_sale_of(staff) == order
    assert counter_paypal.waiting_sale_of(owner) is None
    for sell in (
        lambda **kw: place_counter_sale(
            [QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=staff, **kw
        ),
        lambda **kw: counter_paypal.hold_counter_sale(
            [QuoteItem(stocked.pk, 1)], actor=staff, **kw
        ),
    ):
        with pytest.raises(SaleWaiting) as err:
            sell(sale_key=uuid4().hex)
        assert err.value.number == order.number
    assert Order.objects.count() == 1 and stock(stocked) == (20, 1)
    place_counter_sale([QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=owner)
    place_counter_sale(
        [QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=staff, other_customer=True
    )
    counter_paypal.cancel_held(order, actor=staff)
    assert counter_paypal.waiting_sale_of(staff) is None
    place_counter_sale([QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=staff)


# --- reads -------------------------------------------------------------------------------------
def test_a_held_sale_is_not_the_customers_order_or_amount_due(stocked, owner):
    buyer = make_customer()
    held = hold(owner, (stocked, 2), customer=buyer)
    assert customer_selectors.customer_orders(buyer.pk).total == 0
    card = customer_list_selectors.customer_card(buyer.pk)
    assert card.row.open_balance == 0
    capture(held)
    assert customer_selectors.customer_orders(buyer.pk).total == 1


def test_privacy_erase_waits_for_an_open_sale_with_a_typed_email(stocked, staff):
    order = hold(staff, (stocked, 1), contact=CounterContact(email="anna@example.test"))
    subject = Subject(user_id=make_customer().pk, emails=frozenset({"anna@example.test"}))
    assert OrdersSection().blockers(subject) == ["open_order"]
    counter_paypal.cancel_held(order, actor=staff)
    assert OrdersSection().blockers(subject) == []


def test_the_strip_lists_waiting_and_just_paid_sales_in_one_query(
    stocked, staff, owner, django_assert_num_queries
):
    paid = hold(staff, (stocked, 1))
    capture(paid)
    switched = hold(staff, (stocked, 1))
    counter_paypal.switch_payment(switched, method="cash", actor=staff)
    place_counter_sale([QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=owner)
    waiting = hold(staff, (stocked, 1))
    with django_assert_num_queries(1):
        rows = portal_selectors.waiting_counter_sales()
    assert [(r.number, r.state) for r in rows] == [
        (waiting.number, "waiting"),
        (paid.number, "paid"),
    ]
    assert rows[0].minutes_left == 15 and rows[0].paid_at is None and rows[1].paid_at
    later = timezone.now() + timedelta(minutes=31)
    assert [r.state for r in portal_selectors.waiting_counter_sales(now=later)] == ["waiting"]
    listed = portal_selectors.order_list(channel="store", pay_method="paypal")
    assert [o.pk for o in listed] == [paid.pk]


def test_cancel_is_the_only_action_of_a_held_sale(stocked, staff):
    order = hold(staff, (stocked, 1))

    def offered(role, **kw):
        bal = balance(order)
        state = actions.action_state(
            order, role=role, bal=bal, in_flight=kw.get("in_flight", False),
            request_open=False, manual_confirm=True,
        )  # fmt: skip
        return set(actions.available_actions(state))

    assert offered("staff") == offered("owner") == {"cancel"}
    assert offered("staff", in_flight=True) == set() and offered("customer") == set()
    capture(order, "5.00")
    order = fresh(order)
    assert offered("staff") == set() and offered("owner") == {"cancel"}


# --- fix round 1 -------------------------------------------------------------------------------
@contextmanager
def drifting(variant):
    """The delivery leaves the stock counters wrong: only the deferred trigger notices."""
    real = lifecycle.record_costs

    def drift(o, taken):
        real(o, taken)
        VariantStock.objects.filter(variant=variant).update(reserved=F("reserved") + 1)

    with mock.patch.object(lifecycle, "record_costs", side_effect=drift):
        yield


@pytest.mark.django_db(transaction=True)
def test_a_switch_on_broken_stock_is_refused_and_keeps_no_cash_row(stocked, staff, paypal):
    order = hold(staff, (stocked, 2))
    with drifting(stocked), pytest.raises(HoldRefused) as refused:
        counter_paypal.switch_payment(order, method="cash", actor=staff)
    assert refused.value.code == "completion_failed"
    row = fresh(order)
    assert row.status == "new" and row.delivered_at is None and not payments(row)
    assert "counter_paypal_switched" not in events(row) and stock(stocked) == (20, 2)
    assert_stock_ok()


@pytest.mark.django_db(transaction=True)
def test_clearing_a_review_on_broken_stock_is_refused_and_changes_nothing(stocked, staff, owner):
    order = hold(staff, (stocked, 2))
    with drifting(stocked):
        capture(order)
        with pytest.raises(HoldRefused) as refused:
            review.clear_review(order, actor=owner, reason="goods given")
    assert refused.value.code == "completion_failed"
    row = fresh(order)
    assert row.status == "new" and row.needs_review and payments(row) == [("payment", "paypal")]
    assert "review_cleared" not in events(row) and stock(stocked) == (20, 2)
    assert_stock_ok()


@pytest.mark.parametrize("call", ["cancel_held", "start_cancel"])
def test_only_the_owner_cancels_a_flagged_held_sale(stocked, staff, owner, call):
    order = set_order(hold(staff, (stocked, 2)), needs_review=True)

    def cancel(actor):
        if call == "cancel_held":
            return counter_paypal.cancel_held(order, actor=actor)
        return lifecycle.start_cancel(order, actor=actor, reason="x")

    with pytest.raises(PermissionDeniedError):
        cancel(staff)
    assert fresh(order).status == "new" and stock(stocked) == (20, 2)
    assert cancel(owner).status == "cancelled" and stock(stocked) == (20, 0)


def test_the_cancel_button_of_a_flagged_held_sale_is_the_owners(stocked, staff):
    order = set_order(hold(staff, (stocked, 1)), needs_review=True)

    def offered(role):
        state = actions.action_state(
            order, role=role, bal=balance(order), in_flight=False, request_open=False,
            manual_confirm=True,
        )  # fmt: skip
        return set(actions.available_actions(state))

    assert offered("staff") == set() and offered("owner") == {"cancel"}


def test_a_cancel_that_expected_no_money_is_stale_once_money_landed(stocked, staff, owner):
    order = hold(staff, (stocked, 2))
    capture(order, "10.00")
    with pytest.raises(StaleOrder):
        counter_paypal.cancel_held(order, actor=owner, expected_paid=D("0"))
    assert fresh(order).status == "new"


def test_a_delivered_counter_sale_with_too_much_money_needs_the_owner(stocked, staff):
    order = hold(staff, (stocked, 1))
    capture(order)
    order = fresh(order)
    assert order.status == "delivered"
    capture(order, "1.00")
    state = actions.action_state(
        fresh(order), role="owner", bal=balance(order), in_flight=False, request_open=False,
        manual_confirm=True,
    )  # fmt: skip
    assert state.balance < 0 and actions.needs_owner_correction(state)


def test_the_strip_puts_sales_that_need_attention_before_paid_ones(stocked, staff, owner):
    waiting = hold(owner, (stocked, 1))
    flagged = set_order(hold(staff, (stocked, 1)), needs_review=True)
    paid = hold(staff, (stocked, 1), other_customer=True)
    capture(paid)
    rows = portal_selectors.waiting_counter_sales()
    assert [r.number for r in rows] == [flagged.number, waiting.number, paid.number]
    with mock.patch.object(portal_selectors, "STRIP_LIMIT", 2):
        rows = portal_selectors.waiting_counter_sales()
    assert [r.state for r in rows] == ["review", "waiting"]
