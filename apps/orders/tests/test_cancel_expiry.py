"""Cancel flow, refused delivery, switch to C, expiry (T05, T18-T21b, T35, V12, V15, V17, V25)."""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import CustomerProfile
from apps.orders import hooks
from apps.orders.errors import (
    Overpaid,
    PaymentInFlight,
    PermissionDeniedError,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderCredit, OrderEvent, Payment
from apps.orders.selectors import balance
from apps.orders.services import ledger, lifecycle
from apps.orders.services._common import lock_order, release_stock
from apps.orders.services.expiry import expire_due
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import (
    assert_stock_ok,
    confirmed_c,
    make_customer,
    paypal_in,
    place,
    stock_up,
)
from apps.shop.models import CapKind, CapZone
from apps.stock.models import VariantStock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 20)
    return variant


@pytest.fixture
def corder(owner, staff, stocked) -> Order:
    return confirmed_c(owner, staff, stocked)  # total 50.00


@pytest.fixture
def in_flight():
    """A hook double for plan-006: payments in flight, and a record of voided attempts."""
    saved = hooks.registered_hooks()
    state = {"busy": False, "voided": []}
    hooks.register_has_payment_in_flight(lambda order: state["busy"])
    hooks.register_void_open_attempts(lambda order, reason: state["voided"].append(reason))
    yield state
    hooks.restore_hooks(saved)


def reserved(variant) -> int:
    return VariantStock.objects.get(variant=variant).reserved


# --- cancel ----------------------------------------------------------------------------------
def test_t18c_staff_cancel_with_nothing_paid_goes_straight_to_cancelled(corder, staff):
    variant = corder.lines.get().variant
    assert reserved(variant) == 2
    lifecycle.start_cancel(corder, actor=staff, reason="customer asked")
    corder.refresh_from_db()
    assert corder.status == "cancelled" and corder.cancelling_at and corder.cancelled_at
    assert reserved(variant) == 0
    b = balance(corder)
    assert (b.credits, b.balance) == (corder.total, 0)  # the closing credit
    assert [e.type for e in corder.events.all()][-2:] == ["cancelling", "cancelled"]
    assert_stock_ok()


def test_t18c_staff_cannot_cancel_an_order_with_money_but_the_owner_can(corder, staff, owner):
    ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    with pytest.raises(TransitionRefused):
        lifecycle.start_cancel(corder, actor=staff, reason="x")
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    corder.refresh_from_db()
    assert corder.status == "cancelling" and corder.previous_status == "confirmed"
    assert reserved(corder.lines.get().variant) == 2  # released only at Cancelled


def test_t18_cancelling_blocks_physical_steps_and_finishes_only_at_paid_zero(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    for call in (
        lambda: lifecycle.ready(corder, actor=staff),
        lambda: lifecycle.deliver(corder, actor=staff),
        lambda: lifecycle.confirm_c(corder, actor=staff),
    ):
        with pytest.raises(TransitionRefused):
            call()
    with pytest.raises(TransitionRefused):
        lifecycle.finish_cancel(corder)
    ledger.record_manual_refund(
        row.pk,
        amount=D("20"),
        reason="cancelled",
        reason_code="cancel",
        **panel(row.pk),
        actor=owner,
    )
    corder.refresh_from_db()
    assert corder.status == "cancelled"  # the ledger hook finished it
    b = balance(corder)
    assert (b.paid, b.balance, b.credits) == (0, 0, corder.total)
    assert reserved(corder.lines.get().variant) == 0
    assert_stock_ok()


def test_t18_start_cancel_is_refused_while_a_payment_is_in_flight(corder, staff, owner, in_flight):
    in_flight["busy"] = True
    for who in (staff, owner):
        with pytest.raises(TransitionRefused):
            lifecycle.start_cancel(corder, actor=who, reason="x")
    corder.refresh_from_db()
    assert corder.status == "confirmed" and in_flight["voided"] == []
    in_flight["busy"] = False
    lifecycle.start_cancel(corder, actor=staff, reason="x")
    assert in_flight["voided"] == ["cancelling"]


def test_t18d_hook_finish_waits_for_pending_refunds(corder, staff, owner, in_flight):
    ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    row = Payment.objects.get(order=corder)
    in_flight["busy"] = True  # a refund attempt is pending: a manual refund waits too (R5)
    with pytest.raises(PaymentInFlight):
        ledger.record_manual_refund(
            row.pk, amount=D("20"), reason="x", reason_code="cancel", **panel(row.pk), actor=owner
        )
    corder.refresh_from_db()
    assert corder.status == "cancelling"
    in_flight["busy"] = False
    ledger.record_manual_refund(
        row.pk, amount=D("20"), reason="x", reason_code="cancel", **panel(row.pk), actor=owner
    )  # the ledger hook finishes the cancel once nothing is in flight
    corder.refresh_from_db()
    assert corder.status == "cancelled"


def test_t18b_abort_is_allowed_only_before_any_ledger_row_is_written(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    ledger.record_manual_refund(
        row.pk, amount=D("5"), reason="partial", reason_code="cancel", **panel(row.pk), actor=owner
    )
    with pytest.raises(TransitionRefused):
        lifecycle.abort_cancel(corder, actor=owner, reason="changed my mind")
    corder.refresh_from_db()
    assert corder.status == "cancelling"


def test_t18b_abort_goes_back_to_the_previous_status(corder, staff, owner):
    ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    with pytest.raises(PermissionDeniedError):
        lifecycle.abort_cancel(corder, actor=staff, reason="oops")
    lifecycle.abort_cancel(corder, actor=owner, reason="oops")
    corder.refresh_from_db()
    assert corder.status == "confirmed"
    assert corder.events.filter(type="cancel_aborted").exists()


def test_abort_of_a_new_order_resets_its_window(stocked, owner):
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    paypal_in(o, "10.00")  # money on it, so staff could not cancel; the owner can
    lifecycle.start_cancel(o, actor=owner, reason="x")
    o.refresh_from_db()
    assert o.status == "cancelling" and o.expires_at is None
    lifecycle.abort_cancel(o, actor=owner, reason="x")
    o.refresh_from_db()
    assert o.status == "new" and o.expires_at > timezone.now() + timedelta(hours=47)


# --- refused delivery -------------------------------------------------------------------------
def ready_with(order, staff, amount):
    if amount:
        ledger.record_staff_payment(order, method="cash", amount=D(amount), actor=staff)
    return lifecycle.ready(order, actor=staff)


def test_t19_refused_delivery_keep_credits_the_rest_and_revokes_verified(
    corder, staff, owner, stocked
):
    ready_with(corder, staff, "20")
    buyer_profile = CustomerProfile.objects.get(user_id=corder.user_id)
    assert buyer_profile.verified
    lifecycle.refuse_delivery(corder, actor=staff, reason="not at home")
    corder.refresh_from_db()
    assert corder.status == "delivery_refused" and corder.refused_at
    b = balance(corder)
    assert (b.paid, b.credits, b.balance) == (D("20.00"), D("30.00"), 0)
    assert reserved(stocked) == 0
    buyer_profile.refresh_from_db()
    assert not buyer_profile.verified
    assert_stock_ok()


def test_t19_refund_choice_is_owner_only_and_the_refund_fits_under_the_credits(
    corder, staff, owner
):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    lifecycle.ready(corder, actor=staff)
    with pytest.raises(PermissionDeniedError):
        lifecycle.refuse_delivery(corder, actor=staff, reason="x", deposit="refund")
    lifecycle.refuse_delivery(corder, actor=owner, reason="x", deposit="refund")
    assert corder.events.get(type="delivery_refused").data == {"deposit": "refund"}
    ledger.record_manual_refund(
        row.pk, amount=D("20"), reason="refund", reason_code="refused", **panel(row.pk), actor=owner
    )
    b = balance(corder)
    corder.refresh_from_db()
    assert (b.paid, b.credits, b.balance) == (0, D("50.00"), 0)
    assert not corder.needs_review


def test_t19b_keep_on_a_fully_paid_order_writes_no_credit(corder, staff):
    ready_with(corder, staff, "50")
    lifecycle.refuse_delivery(corder, actor=staff, reason="x")
    assert not OrderCredit.objects.filter(order=corder).exists()
    assert balance(corder).balance == 0


def test_t19b_an_overpaid_order_is_refused_and_flagged(corder, staff):
    ready_with(corder, staff, "50")
    Payment.objects.create(order=corder, kind="payment", method="cash", amount=D("5.00"))
    with pytest.raises(Overpaid):
        lifecycle.refuse_delivery(corder, actor=staff, reason="x")
    corder.refresh_from_db()
    assert corder.status == "ready_for_pickup" and corder.needs_review
    assert corder.review_reason == "overpaid"


# --- switch to C (T35) ---------------------------------------------------------------------
def test_t35_switch_to_c_rules(stocked, owner, staff, in_flight):
    a = place((stocked, 2), option="A", delivery="pickup").order  # a guest order
    with pytest.raises(PermissionDeniedError):
        lifecycle.switch_to_c(a, actor=staff, reason="phone call")
    lifecycle.switch_to_c(a, actor=owner, reason="phone call")
    a.refresh_from_db()
    assert a.payment_option == "C" and a.expires_at > timezone.now() + timedelta(hours=47)
    assert in_flight["voided"] == ["switched_to_c"]
    assert OrderEvent.objects.filter(order=a, type="option_switched").exists()
    with pytest.raises(TransitionRefused):  # already C
        lifecycle.switch_to_c(a, actor=owner, reason="again")
    std = place((stocked, 2), option="A", delivery="standard", ip="i2", session="s2").order
    with pytest.raises(TransitionRefused):  # D1: Standard shipping never allows C
        lifecycle.switch_to_c(std, actor=owner, reason="x")
    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
    CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")
    exp = place(
        (stocked, 2), option="A", delivery="express", cap="50100", ip="i3", session="s3"
    ).order
    lifecycle.switch_to_c(exp, actor=owner, reason="ok")
    busy = place((stocked, 2), option="A", delivery="pickup", ip="i4", session="s4").order
    in_flight["busy"] = True
    with pytest.raises(PaymentInFlight):
        lifecycle.switch_to_c(busy, actor=owner, reason="x")
    in_flight["busy"] = False
    paypal_in(busy, busy.total)  # confirmed now
    with pytest.raises(TransitionRefused):
        lifecycle.switch_to_c(busy, actor=owner, reason="x")


# --- reject and expiry -----------------------------------------------------------------------
def test_t20_reject_releases_stock_and_closes_the_balance(stocked, staff):
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    with pytest.raises(ValidationFailed):
        lifecycle.reject(o, actor=staff, reason="  ")
    lifecycle.reject(o, actor=staff, reason="cannot supply")
    o.refresh_from_db()
    assert o.status == "rejected" and o.expires_at is None
    assert reserved(stocked) == 0 and balance(o).balance == 0
    assert_stock_ok()


def test_reject_is_only_for_c_orders_without_money(stocked, staff):
    a = place((stocked, 2), option="A").order
    with pytest.raises(TransitionRefused):
        lifecycle.reject(a, actor=staff, reason="x")
    buyer = make_customer(verified=True)
    c = place((stocked, 2), option="C", delivery="pickup", user=buyer, ip="i2", session="s2").order
    paypal_in(c, "5.00")
    with pytest.raises(TransitionRefused):
        lifecycle.reject(c, actor=staff, reason="x")


def age(order: Order, **delta) -> None:
    Order.objects.filter(pk=order.pk).update(expires_at=timezone.now() - timedelta(**delta))


def test_t21_a_and_b_expire_after_their_window_and_release_stock(stocked):
    a = place((stocked, 2), option="A").order
    b = place((stocked, 1), option="B", delivery="pickup", user=make_customer(), ip="i2").order
    fresh = place((stocked, 1), option="A", ip="i3", session="s3").order
    age(a, minutes=1)
    age(b, seconds=1)
    assert reserved(stocked) == 4
    assert "expired 2" in expire_due()
    for o in (a, b):
        o.refresh_from_db()
        assert o.status == "expired" and o.expired_at and o.expires_at is None
        assert balance(o).balance == 0 and balance(o).credits == o.total
    fresh.refresh_from_db()
    assert fresh.status == "new" and reserved(stocked) == 1
    assert "expired 0" in expire_due()  # nothing left, nothing changes
    assert_stock_ok()


def test_t21_an_order_with_a_payment_in_flight_is_skipped(stocked, in_flight):
    a = place((stocked, 2), option="A").order
    age(a, minutes=5)
    in_flight["busy"] = True
    assert "skipped 1" in expire_due()
    a.refresh_from_db()
    assert a.status == "new" and reserved(stocked) == 2
    in_flight["busy"] = False
    expire_due()
    a.refresh_from_db()
    assert a.status == "expired" and in_flight["voided"] == ["expired"]


def test_t20_c_orders_expire_after_48_hours(stocked):
    buyer = make_customer(verified=True)
    c = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    Order.objects.filter(pk=c.pk).update(created_at=timezone.now() - timedelta(hours=47))
    expire_due()
    c.refresh_from_db()
    assert c.status == "new"  # the window is `expires_at`, not created_at
    age(c, hours=1)
    expire_due()
    c.refresh_from_db()
    assert c.status == "expired"


def test_t21b_b_with_deposit_gets_the_long_window_then_is_flagged_not_expired(stocked, owner):
    b = place((stocked, 2), option="B", delivery="pickup", user=make_customer(), ip="i2").order
    paypal_in(b, b.deposit_amount)
    assert not b.needs_review and b.expires_at > timezone.now() + timedelta(hours=47)
    expire_due()
    b.refresh_from_db()
    assert b.status == "new"  # still inside the long window
    age(b, minutes=1)
    assert "flagged 1" in expire_due()
    b.refresh_from_db()
    assert b.status == "new" and b.needs_review and b.review_reason == "expired_with_money"
    assert reserved(stocked) == 2
    assert "expired 0" in expire_due() and "flagged 0" in expire_due()  # skipped from now on
    assert OrderEvent.objects.filter(order=b, type="review_flagged").count() == 1


def test_t05_double_release_leaves_stock_unchanged(stocked, staff):
    a = place((stocked, 2), option="A").order
    place((stocked, 3), option="A", ip="i2", session="s2")
    age(a, minutes=1)
    expire_due()
    assert reserved(stocked) == 3
    with pytest.raises(TransitionRefused):  # cancel after expiry is not in the table
        lifecycle.start_cancel(a, actor=staff, reason="late")
    with transaction.atomic():
        locked = lock_order(a.pk)
        assert release_stock(locked) == 0  # a second release changes nothing
    assert reserved(stocked) == 3
    assert_stock_ok()


def test_expire_due_continues_past_a_failing_order_and_flags_it_once(stocked):
    first = place((stocked, 1), option="A").order
    second = place((stocked, 1), option="A", ip="i2", session="s2").order
    third = place((stocked, 1), option="A", ip="i3", session="s3").order
    for o in (first, second, third):
        age(o, minutes=1)
    real = release_stock

    def flaky(order):
        if order.pk == second.pk:
            raise RuntimeError("boom")
        return real(order)

    with mock.patch("apps.orders.services.expiry.release_stock", flaky):
        assert "failed 1" in expire_due()
        assert "failed 0" in expire_due()  # the flagged order is skipped now
    statuses = {o.pk: Order.objects.get(pk=o.pk).status for o in (first, second, third)}
    assert statuses == {first.pk: "expired", second.pk: "new", third.pk: "expired"}
    second.refresh_from_db()
    assert second.needs_review and second.review_reason == "expiry_failed"
    assert reserved(stocked) == 1
    assert_stock_ok()


def test_expire_and_release_call_the_registered_providers_at_call_time(stocked):
    from apps.orders.pricing_providers import isolated_registry, register_provider
    from apps.orders.tests.pricing_helpers import FakeCoupon

    a = place((stocked, 2), option="A").order
    with isolated_registry():
        provider = FakeCoupon()
        register_provider("coupon", provider)
        age(a, minutes=1)
        expire_due()
        assert provider.calls == [("release", a.pk)]
        with transaction.atomic():
            release_stock(lock_order(a.pk))
        assert [c[0] for c in provider.calls] == [
            "release",
            "release",
        ]  # idempotent: provider's job
