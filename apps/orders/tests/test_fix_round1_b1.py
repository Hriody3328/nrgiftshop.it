"""Fix round 1 part B (plan-007): M1 (a third party cannot strip Verified), L3 (no pickup PIN on
the account link of a linked guest order), F5 (My orders badge counts credits). Fix round 2:
counter sales are the customer's own orders, Verified resting only on linked guest orders is
revoked, the Verified alert does not depend on the flag, staff get no customer profile."""

from decimal import Decimal

import pytest

from apps.accounts.models import CustomerProfile
from apps.accounts.services import revoke_verified
from apps.notify.models import NotificationOutbox
from apps.orders import selectors
from apps.orders.customer_selectors import customer_orders
from apps.orders.models import Order, OrderEvent
from apps.orders.pricing import QuoteItem
from apps.orders.services import ledger, lifecycle, review
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import make_customer, place, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 20)
    return variant


def verified(user) -> bool:
    return CustomerProfile.objects.get(user=user).verified


def c_order(stocked, staff, buyer, *, linked_guest: bool) -> Order:
    """A confirmed pay-on-delivery order of `buyer`; `linked_guest` makes it look like a guest
    order that was linked to the account afterwards (not placed while logged in)."""
    order = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    lifecycle.confirm_c(order, actor=staff)
    if linked_guest:
        Order.objects.filter(pk=order.pk).update(placed_while_logged_in=False)
        order.refresh_from_db()
    return order


def review_alerts(order) -> int:
    return NotificationOutbox.objects.filter(
        dedupe_key__contains=f"order-{order.pk}-review-"
    ).count()


def verified_alerts(order) -> int:
    return NotificationOutbox.objects.filter(
        dedupe_key__contains=f"order-{order.pk}-verified-check"
    ).count()


def own_counter_sale(stocked, owner, buyer) -> Order:
    """A paid, delivered order the customer made in person: their own basis for Verified (only
    the owner may attach a customer to a counter sale)."""
    return create_counter_sale(
        [QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=owner, customer=buyer
    )


# --- M1 ----------------------------------------------------------------------------------------
def test_m1_refused_linked_guest_order_keeps_verified_and_flags_review(stocked, staff, owner):
    buyer = make_customer(verified=True)
    own_counter_sale(stocked, owner, buyer)
    order = c_order(stocked, staff, buyer, linked_guest=True)
    ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    lifecycle.ready(order, actor=staff)
    lifecycle.refuse_delivery(order, actor=staff, reason="not at home")
    order.refresh_from_db()
    assert verified(buyer)
    assert order.status == "delivery_refused" and order.needs_review
    assert OrderEvent.objects.filter(order=order, type="review_flagged").exists()
    assert review_alerts(order) >= 1
    assert verified_alerts(order) >= 1


def test_m1_refused_account_placed_order_still_revokes(stocked, staff, owner):
    buyer = make_customer(verified=True)
    order = c_order(stocked, staff, buyer, linked_guest=False)
    ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    lifecycle.ready(order, actor=staff)
    lifecycle.refuse_delivery(order, actor=staff, reason="not at home")
    order.refresh_from_db()
    assert not verified(buyer)
    assert not order.needs_review


def test_m1_reversal_on_linked_guest_order_keeps_verified_and_flags_review(stocked, staff, owner):
    buyer = make_customer(verified=True)
    own_counter_sale(stocked, owner, buyer)
    order = c_order(stocked, staff, buyer, linked_guest=True)
    row = ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    ledger.reverse_staff_payment(
        row.pk, amount=D("10"), reason="bounced", **panel(row.pk), actor=owner
    )
    order.refresh_from_db()
    assert verified(buyer)
    assert order.needs_review
    assert review_alerts(order) >= 1
    assert verified_alerts(order) >= 1


# --- fix round 2 -------------------------------------------------------------------------------
def test_r2_reversal_on_linked_guest_order_without_own_orders_revokes(stocked, staff, owner):
    """Self-dealing: Verified that rests only on linked guest orders does not survive the
    customer's own chargeback on one of them."""
    buyer = make_customer(verified=True)
    order = c_order(stocked, staff, buyer, linked_guest=True)
    row = ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    ledger.reverse_staff_payment(
        row.pk, amount=D("10"), reason="bounced", **panel(row.pk), actor=owner
    )
    order.refresh_from_db()
    assert not verified(buyer)
    assert verified_alerts(order) == 0


def test_r2_refused_linked_guest_order_without_own_orders_revokes(stocked, staff, owner):
    buyer = make_customer(verified=True)
    order = c_order(stocked, staff, buyer, linked_guest=True)
    ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    lifecycle.ready(order, actor=staff)
    lifecycle.refuse_delivery(order, actor=staff, reason="not at home")
    assert not verified(buyer)


def test_r2_counter_sale_reversal_revokes(stocked, staff, owner):
    """A counter sale is the customer's own order (staff attached them in person)."""
    buyer = make_customer()
    sale = own_counter_sale(stocked, owner, buyer)
    assert verified(buyer)  # granted on delivery
    row = sale.payments.get()
    ledger.reverse_staff_payment(
        row.pk, amount=row.amount, reason="bounced", **panel(row.pk), actor=owner
    )
    sale.refresh_from_db()
    assert not verified(buyer)
    assert verified_alerts(sale) == 0


def test_r2_already_flagged_order_still_alerts_about_verified(stocked, staff, owner):
    """A PayPal risk flags the order before the reversal row: the Verified alert must not depend
    on the flag's first reason."""
    buyer = make_customer(verified=True)
    own_counter_sale(stocked, owner, buyer)
    order = c_order(stocked, staff, buyer, linked_guest=True)
    row = ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    review.flag_review(order, "PayPal reversal / chargeback")
    ledger.reverse_staff_payment(
        row.pk, amount=D("10"), reason="bounced", **panel(row.pk), actor=owner
    )
    order.refresh_from_db()
    assert verified(buyer)
    assert order.review_reason == "PayPal reversal / chargeback"
    assert verified_alerts(order) >= 1


def test_r2_linked_guest_order_of_an_unverified_customer_is_not_flagged(stocked, staff, owner):
    buyer = make_customer()
    own_counter_sale(stocked, owner, buyer)
    order = c_order(stocked, staff, buyer, linked_guest=True)
    row = ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    revoke_verified(buyer, "test")  # e.g. an earlier refusal took it away
    ledger.reverse_staff_payment(
        row.pk, amount=D("10"), reason="bounced", **panel(row.pk), actor=owner
    )
    order.refresh_from_db()
    assert not order.needs_review
    assert verified_alerts(order) == 0


def test_r2_staff_account_gets_no_customer_profile(stocked, staff):
    order = place((stocked, 1), option="A", delivery="pickup").order
    Order.objects.filter(pk=order.pk).update(user=staff, placed_while_logged_in=True)
    order.refresh_from_db()
    review.revoke_verified_or_flag(order, "delivery refused")
    assert not CustomerProfile.objects.filter(user=staff).exists()


def test_m1_reversal_on_account_placed_order_still_revokes(stocked, staff, owner):
    buyer = make_customer(verified=True)
    order = c_order(stocked, staff, buyer, linked_guest=False)
    row = ledger.record_staff_payment(order, method="cash", amount=D("10"), actor=staff)
    ledger.reverse_staff_payment(
        row.pk, amount=D("10"), reason="bounced", **panel(row.pk), actor=owner
    )
    order.refresh_from_db()
    assert not verified(buyer)
    assert not order.needs_review


# --- L3 ----------------------------------------------------------------------------------------
def test_l3_pickup_pin_is_hidden_for_a_linked_guest_order_without_a_grant(stocked):
    buyer = make_customer()
    order = place((stocked, 1), option="A", delivery="pickup", user=buyer).order
    assert selectors.tracking_view(order)["pickup_pin"]
    Order.objects.filter(pk=order.pk).update(placed_while_logged_in=False)
    order.refresh_from_db()
    assert selectors.tracking_view(order, pin_allowed=False)["pickup_pin"] is None


def test_l3_may_see_pickup_pin_rules(rf, stocked):
    buyer = make_customer()
    order = place((stocked, 1), option="A", delivery="pickup", user=buyer).order
    request = rf.get("/")
    request.session = {}
    assert selectors.may_see_pickup_pin(request, order)  # the account holder placed it
    Order.objects.filter(pk=order.pk).update(placed_while_logged_in=False)
    order.refresh_from_db()
    assert not selectors.may_see_pickup_pin(request, order)  # only the account link


# --- F5 ----------------------------------------------------------------------------------------
def test_f5_my_orders_badge_counts_credits(stocked, owner, staff):
    buyer = make_customer(verified=True)
    order = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    lifecycle.confirm_c(order, actor=staff)
    assert order.total == D("50.00")
    ledger.record_credit(order, amount=D("20"), reason="gift", **panel(order), actor=owner)
    ledger.record_staff_payment(order, method="cash", amount=D("30"), actor=staff)
    row = customer_orders(buyer.pk).rows[0]
    assert row.paid == D("30.00") and row.payment_badge == "paid"
