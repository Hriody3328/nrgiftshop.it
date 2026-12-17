"""ship / ready / deliver / collect_and_deliver, the pickup PIN, Verified hooks, owner-only
actions (T14, T15, T25, T27, T38, V21, V25)."""

from decimal import Decimal

import pytest

from apps.accounts.models import CustomerProfile
from apps.accounts.services import revoke_verified
from apps.notify.models import NotificationOutbox
from apps.orders import hooks
from apps.orders.errors import (
    PaymentRefused,
    PermissionDeniedError,
    PinBlocked,
    PinWrong,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderCost, OrderLine, OrderLineCost, OrderStatus
from apps.orders.pin import pin_for
from apps.orders.services import ledger, lifecycle
from apps.orders.services.review import clear_review, flag_review
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import (
    assert_stock_ok,
    confirmed_c,
    confirmed_c_express,
    make_customer,
    paypal_in,
    place,
    stock_up,
)
from apps.stock.models import StockReservation, VariantStock
from apps.stock.services.reservations import LotTaken

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 20)
    return variant


@pytest.fixture
def corder(owner, staff, stocked) -> Order:
    return confirmed_c(owner, staff, stocked)  # C, pickup, confirmed, total 50.00


def pin(order) -> str:
    order.refresh_from_db()
    return pin_for(order.pk, order.pin_version)


def paid_ready(order, staff) -> Order:
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    return lifecycle.ready(order, actor=staff)


def stock_of(variant) -> tuple[int, int]:
    row = VariantStock.objects.get(variant=variant)
    return row.on_hand, row.reserved


def test_t14_ship_ready_and_deliver_are_blocked_by_the_review_flag(owner, staff, stocked, corder):
    flag_review(corder, "check me")
    with pytest.raises(TransitionRefused):
        lifecycle.ready(corder, actor=staff)
    shipped = confirmed_c_express(owner, staff, stocked)
    paid = ledger.record_staff_payment(shipped, method="cash", amount=shipped.total, actor=staff)
    assert paid.amount == shipped.total
    flag_review(shipped, "check me")
    with pytest.raises(TransitionRefused):
        lifecycle.ship(shipped, actor=staff)
    clear_review(shipped, actor=owner, reason="ok")
    lifecycle.ship(shipped, actor=staff)
    flag_review(shipped, "again")
    with pytest.raises(TransitionRefused):
        lifecycle.deliver(shipped, actor=staff)
    shipped.refresh_from_db()
    assert shipped.status == "shipped"


def test_ship_is_not_for_pickup_and_ready_is_only_for_pickup(owner, staff, stocked, corder):
    with pytest.raises(TransitionRefused):
        lifecycle.ship(corder, actor=staff)
    express = confirmed_c_express(owner, staff, stocked)
    with pytest.raises(TransitionRefused):
        lifecycle.ready(express, actor=staff)


def test_t14_deliver_with_a_balance_is_refused_and_stock_is_untouched(corder, staff):
    lifecycle.ready(corder, actor=staff)
    before = stock_of(corder.lines.get().variant)
    with pytest.raises(TransitionRefused):
        lifecycle.deliver(corder, actor=staff, pin=pin(corder))
    assert stock_of(corder.lines.get().variant) == before
    corder.refresh_from_db()
    assert corder.status == "ready_for_pickup"


def test_deliver_consumes_stock_freezes_cost_and_profit(corder, staff):
    variant = corder.lines.get().variant
    paid_ready(corder, staff)
    assert stock_of(variant) == (20, 2)
    lifecycle.deliver(corder, actor=staff, pin=pin(corder))
    corder.refresh_from_db()
    assert corder.status == "delivered" and corder.delivered_at
    assert stock_of(variant) == (18, 0)
    assert StockReservation.objects.get(order_line__order=corder).status == "consumed"
    cost = OrderLineCost.objects.get(order_line__order=corder)
    assert (cost.cost_total, cost.profit, cost.cost_mixed_vat) == (D("10.00"), D("40.00"), False)
    assert OrderCost.objects.get(order=corder).shipping_cost_to_shop == 0
    assert_stock_ok()


def test_record_costs_flags_lots_that_mix_vat_modes(corder, staff):
    from apps.orders.services.lifecycle import record_costs

    line = OrderLine.objects.get(order=corder)
    taken = [
        LotTaken(line.pk, line.variant_id, 1, 1, D("5.00"), True),
        LotTaken(line.pk, line.variant_id, 2, 1, D("6.00"), False),
    ]
    record_costs(corder, taken)
    row = OrderLineCost.objects.get(order_line=line)
    assert row.cost_mixed_vat and row.cost_total == D("11.00") and row.profit == D("39.00")


def test_t38_pickup_pin_missing_wrong_lockout_and_reset(corder, staff, owner):
    paid_ready(corder, staff)
    good = pin(corder)
    for attempt in ("", "000000" if good != "000000" else "111111", "abc"):
        with pytest.raises(PinWrong):
            lifecycle.deliver(corder, actor=staff, pin=attempt)
    corder.refresh_from_db()
    assert corder.pin_failures == 3 and corder.status == "ready_for_pickup"
    with pytest.raises(PinWrong):
        lifecycle.deliver(corder, actor=staff, pin="x")
    with pytest.raises(PinBlocked):  # the 5th wrong try blocks and alerts the owner
        lifecycle.deliver(corder, actor=staff, pin="y")
    assert NotificationOutbox.objects.filter(dedupe_key__contains="pinlock").exists()
    with pytest.raises(PinBlocked):  # even the right PIN is refused now
        lifecycle.deliver(corder, actor=staff, pin=good)
    with pytest.raises(PermissionDeniedError):
        lifecycle.reset_pin(corder, actor=staff, reason="customer here")
    lifecycle.reset_pin(corder, actor=owner, reason="customer here")
    with pytest.raises(PinWrong):  # the old PIN is dead
        lifecycle.deliver(corder, actor=staff, pin=good)
    lifecycle.deliver(corder, actor=staff, pin=pin(corder))
    corder.refresh_from_db()
    assert corder.status == "delivered"


def test_pin_is_derived_six_digits_and_changes_with_the_version(corder):
    a, b = pin_for(corder.pk, 0), pin_for(corder.pk, 1)
    assert len(a) == 6 and a.isdigit() and a != b
    assert pin_for(corder.pk, 0) == a


def test_t15_collect_and_deliver_takes_exactly_the_balance(corder, staff):
    lifecycle.ready(corder, actor=staff)
    p = pin(corder)
    with pytest.raises(TransitionRefused):
        lifecycle.collect_and_deliver(corder, actor=staff, method="cash", amount=D("49.99"), pin=p)
    with pytest.raises(TransitionRefused):
        lifecycle.collect_and_deliver(corder, actor=staff, method="cash", amount=D("50.01"), pin=p)
    with pytest.raises(PaymentRefused):
        lifecycle.collect_and_deliver(corder, actor=staff, method="paypal", amount=D("50"), pin=p)
    with pytest.raises(ValidationFailed):
        lifecycle.collect_and_deliver(
            corder, actor=staff, method="bank_transfer", amount=D("50"), pin=p
        )
    with pytest.raises(PinWrong):  # a wrong PIN writes no money
        lifecycle.collect_and_deliver(corder, actor=staff, method="cash", amount=D("50"), pin="bad")
    assert not corder.payments.exists()
    lifecycle.collect_and_deliver(corder, actor=staff, method="cash", amount=D("50"), pin=p)
    corder.refresh_from_db()
    assert corder.status == "delivered"
    assert corder.payments.get().amount == D("50.00") and corder.payments.get().method == "cash"
    assert_stock_ok()


def test_staff_cannot_ship_ready_or_deliver_their_own_order(stocked, staff):
    o = place((stocked, 2), option="A", delivery="pickup", user=staff).order
    paypal_in(o, o.total)
    with pytest.raises(PermissionDeniedError):
        lifecycle.ready(o, actor=staff)
    Order.objects.filter(pk=o.pk).update(status="ready_for_pickup")
    with pytest.raises(PermissionDeniedError):
        lifecycle.deliver(o, actor=staff, pin=pin(o))


def test_own_email_counts_as_an_own_order(stocked, owner, staff, monkeypatch):
    """A guest order typed with the actor's own email address is still their own order."""
    # The plan-008 Q6 ship check (fulfilment: a standard order needs a live shipment) is
    # not what this test is about; its own tests live in apps/fulfilment.
    monkeypatch.setattr("apps.orders.hooks.fire_ship_check", lambda order: None)
    o = place((stocked, 2), option="A", email=staff.email.upper()).order
    paypal_in(o, o.total)
    with pytest.raises(PermissionDeniedError):
        lifecycle.ship(o, actor=staff)
    lifecycle.ship(o, actor=owner)


def test_delivering_lines_in_descending_variant_order_has_no_lock_error(
    owner, staff, stocked, variant2
):
    stock_up(owner, variant2, 20)
    hi, lo = sorted([stocked, variant2], key=lambda v: -v.pk)
    o = place(items=_items((hi, 9), (lo, 4)), option="A", delivery="pickup").order
    paypal_in(o, o.total)
    lifecycle.ready(o, actor=staff)
    lifecycle.deliver(o, actor=staff, pin=pin(o))
    assert stock_of(hi) == (11, 0) and stock_of(lo) == (16, 0)
    assert_stock_ok()


def _items(*pairs):
    from apps.orders.tests.svc import items_of

    return items_of(*pairs)


# --- Verified hooks (T25) ----------------------------------------------------------------
def deliver_a(order, staff):
    lifecycle.ready(order, actor=staff)
    lifecycle.deliver(order, actor=staff, pin=pin(order))


def test_t25_delivery_with_real_money_grants_verified(stocked, staff):
    buyer = make_customer()
    o = place((stocked, 2), option="A", delivery="pickup", user=buyer).order
    paypal_in(o, o.total)
    deliver_a(o, staff)
    assert CustomerProfile.objects.get(user=buyer).verified


def test_t25_delivery_paid_only_by_credits_does_not_grant_verified(stocked, staff, owner):
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    lifecycle.confirm_c(o, actor=staff)
    ledger.record_credit(o, amount=o.total, reason="gift", **panel(o), actor=owner)
    revoke_verified(buyer, "test")  # only the delivery of an order with real money may grant it
    deliver_a(o, staff)
    o.refresh_from_db()
    assert o.status == "delivered"
    assert not CustomerProfile.objects.get(user=buyer).verified


def test_t25_a_reversal_revokes_verified(stocked, staff, owner):
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    lifecycle.confirm_c(o, actor=staff)
    row = ledger.record_staff_payment(o, method="cash", amount=D("10"), actor=staff)
    assert CustomerProfile.objects.get(user=buyer).verified
    ledger.reverse_staff_payment(
        row.pk, amount=D("10"), reason="bounced", **panel(row.pk), actor=owner
    )
    assert not CustomerProfile.objects.get(user=buyer).verified


def test_guest_delivery_fires_the_hook_without_a_user(corder, staff):
    seen = []
    saved = hooks.registered_hooks()
    hooks.register_on_delivered(seen.append)
    try:
        paid_ready(corder, staff)
        lifecycle.deliver(corder, actor=staff, pin=pin(corder))
    finally:
        hooks.restore_hooks(saved)
    assert len(seen) == 1 and seen[0].pk == corder.pk


def test_t27_owner_only_actions_are_refused_for_staff(corder, staff):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("5"), actor=staff)
    refused = [
        lambda: lifecycle.reset_pin(corder, actor=staff, reason="r"),
        lambda: lifecycle.abort_cancel(corder, actor=staff, reason="r"),
        lambda: lifecycle.switch_to_c(corder, actor=staff, reason="r"),
        lambda: clear_review(corder, actor=staff, reason="r"),
        lambda: ledger.record_credit(
            corder, amount=D("1"), reason="r", **panel(corder), actor=staff
        ),
        lambda: ledger.reverse_staff_payment(
            row.pk, amount=D("1"), reason="r", **panel(row.pk), actor=staff
        ),
        lambda: ledger.record_manual_refund(
            row.pk, amount=D("1"), reason="r", reason_code="late", **panel(row.pk), actor=staff
        ),
    ]
    for call in refused:
        with pytest.raises(PermissionDeniedError):
            call()


def test_customers_and_none_cannot_run_staff_services(corder):
    buyer = make_customer()
    for actor in (buyer, None):
        with pytest.raises(PermissionDeniedError):
            lifecycle.ready(corder, actor=actor)  # type: ignore[arg-type]
    assert OrderStatus(corder.status) == OrderStatus.CONFIRMED
