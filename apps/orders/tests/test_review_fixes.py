"""Regression tests for the fix round after the review of plan-005 Build A (items 1-22)."""

import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.utils import timezone

from apps.accounts.models import CustomerProfile
from apps.core import tick_registry
from apps.notify.models import NotificationOutbox
from apps.orders import hooks, tokens
from apps.orders.errors import (
    PaymentInFlight,
    PaymentRefused,
    PermissionDeniedError,
    PinWrong,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.pin import pin_for, pin_matches
from apps.orders.pricing import QuoteItem
from apps.orders.selectors import CUSTOMER_EVENTS, balance, tracking_view
from apps.orders.services import ledger, lifecycle
from apps.orders.services._common import add_event
from apps.orders.services.access import resend_link, rotate_token
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.services.maintenance import blank_hashes
from apps.orders.services.review import clear_review, flag_review
from apps.orders.tests.factories import make_order, make_payment
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import (
    assert_stock_ok,
    confirmed_c,
    make_customer,
    paypal_in,
    place,
    stock_up,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 40)
    return variant


@pytest.fixture
def corder(owner, staff, stocked) -> Order:
    return confirmed_c(owner, staff, stocked)  # C, pickup, confirmed, total 50.00


@pytest.fixture
def in_flight():
    saved = hooks.registered_hooks()
    state = {"busy": False}
    hooks.register_has_payment_in_flight(lambda order: state["busy"])
    hooks.register_void_open_attempts(lambda order, reason: None)
    yield state
    hooks.restore_hooks(saved)


FULLWIDTH = "".join(chr(0xFF10 + int(c)) for c in "123456")


def pin(order) -> str:
    order.refresh_from_db()
    return pin_for(order.pk, order.pin_version)


# 1 -----------------------------------------------------------------------------------------
def test_1_a_goodwill_credit_on_a_fully_paid_order_is_refused(corder, staff, owner):
    ledger.record_staff_payment(corder, method="cash", amount=corder.total, actor=staff)
    lifecycle.ready(corder, actor=staff)
    with pytest.raises(PaymentRefused):
        ledger.record_credit(
            corder, amount=D("10.00"), reason="goodwill", **panel(corder), actor=owner
        )
    assert balance(corder).balance == 0
    lifecycle.deliver(corder, actor=staff, pin=pin(corder))  # still deliverable


def test_1_a_credit_may_not_exceed_the_balance_still_due(corder, staff, owner):
    ledger.record_staff_payment(corder, method="cash", amount=D("40"), actor=staff)
    with pytest.raises(PaymentRefused):
        ledger.record_credit(
            corder, amount=D("10.01"), reason="goodwill", **panel(corder), actor=owner
        )
    ledger.record_credit(corder, amount=D("10.00"), reason="goodwill", **panel(corder), actor=owner)
    assert balance(corder).balance == 0


def test_1_a_refund_first_absorbs_an_overpayment_without_a_credit(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("50"), actor=staff)
    Payment.objects.create(order=corder, kind="payment", method="cash", amount=D("10.00"))
    assert balance(corder).balance == D("-10.00")
    ledger.record_manual_refund(
        row.pk,
        amount=D("10.00"),
        reason="overpaid",
        reason_code="correction",
        **panel(row.pk),
        actor=owner,
    )
    b = balance(corder)
    assert (b.paid, b.credits, b.balance) == (D("50.00"), 0, 0)
    corder.refresh_from_db()
    assert not corder.needs_review
    # a normal refund still writes the equal credit (a `late` refund needs a final status)
    Order.objects.filter(pk=corder.pk).update(status="cancelled")
    ledger.record_manual_refund(
        row.pk,
        amount=D("5.00"),
        reason="returned",
        reason_code="late",
        **panel(row.pk),
        actor=owner,
    )
    b = balance(corder)
    assert (b.paid, b.credits, b.balance) == (D("45.00"), D("5.00"), 0)


def test_1_a_refund_bigger_than_the_overpayment_credits_only_the_rest(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("50"), actor=staff)
    Payment.objects.create(order=corder, kind="payment", method="cash", amount=D("4.00"))
    Order.objects.filter(pk=corder.pk).update(status="cancelled")  # `late` needs a final status
    ledger.record_manual_refund(
        row.pk, amount=D("10.00"), reason="x", reason_code="late", **panel(row.pk), actor=owner
    )
    b = balance(corder)
    assert (b.paid, b.credits, b.balance) == (D("44.00"), D("6.00"), 0)


# 4 -----------------------------------------------------------------------------------------
def test_4_every_flag_event_alerts_the_owners_again(corder, owner):
    before = NotificationOutbox.objects.count()
    flag_review(corder, "first")
    mid = NotificationOutbox.objects.count()
    assert not flag_review(corder, "while flagged")  # no change, no alert
    assert NotificationOutbox.objects.count() == mid
    clear_review(corder, actor=owner, reason="ok")
    flag_review(corder, "chargeback")
    assert mid > before and NotificationOutbox.objects.count() > mid


# 5 -----------------------------------------------------------------------------------------
def test_5_own_order_is_refused_on_every_service(owner, staff):
    mine = {"user": owner, "delivery_method": "pickup", "payment_option": "C"}
    paid = make_order(status="confirmed", **mine)
    row = make_payment(paid, method="cash", amount=D("10.00"))
    ready = make_order(status="ready_for_pickup", email=staff.email, **{**mine, "user": None})
    new_a = make_order(user=owner, delivery_method="pickup", payment_option="A")
    flagged = make_order(status="confirmed", needs_review=True, review_reason="x", **mine)
    calls = [
        lambda: ledger.record_credit(paid, amount=D("1"), reason="r", **panel(paid), actor=owner),
        lambda: ledger.record_manual_refund(
            row.pk, amount=D("1"), reason="r", reason_code="late", **panel(row.pk), actor=owner
        ),
        lambda: ledger.reverse_staff_payment(
            row.pk, amount=D("1"), reason="r", **panel(row.pk), actor=owner
        ),
        lambda: lifecycle.switch_to_c(new_a, actor=owner, reason="r"),
        lambda: clear_review(flagged, actor=owner, reason="r"),
        lambda: lifecycle.refuse_delivery(ready, actor=staff, reason="r"),
        lambda: lifecycle.ready(paid, actor=owner),
    ]
    for call in calls:
        with pytest.raises(PermissionDeniedError):
            call()


def test_5_a_counter_sale_customer_is_an_owner_only_choice_and_never_the_actor(
    stocked, owner, staff
):
    item = [QuoteItem(stocked.pk, 1)]
    with pytest.raises(PermissionDeniedError):
        create_counter_sale(item, CounterPayment("cash"), actor=staff, customer=make_customer())
    with pytest.raises(PermissionDeniedError):
        create_counter_sale(item, CounterPayment("cash"), actor=owner, customer=owner)


def test_5_a_refused_delivery_always_alerts_the_owners(corder, staff):
    lifecycle.ready(corder, actor=staff)
    before = NotificationOutbox.objects.filter(dedupe_key__contains="delivery-refused").count()
    lifecycle.refuse_delivery(corder, actor=staff, reason="not at home")
    after = NotificationOutbox.objects.filter(dedupe_key__contains="delivery-refused").count()
    assert after > before == 0


# 7 -----------------------------------------------------------------------------------------
def test_7_resend_link_checks_the_email_and_rotates_with_a_rate_limit(stocked):
    placed = place((stocked, 1), email="Guest@Example.test")
    o = placed.order
    assert resend_link("NR-0000-000000", "guest@example.test") is None  # no such order
    assert resend_link(o.number, "wrong@example.test") is None
    assert not OrderEvent.objects.filter(order=o, type="link_rotated").exists()
    raw = resend_link(o.number, " GUEST@example.test ")
    assert raw and raw != placed.raw_token
    o.refresh_from_db()
    assert o.access_token_hash == tokens.hash_token(raw)
    assert resend_link(o.number, "guest@example.test") is None  # 1 per 10 minutes
    assert OrderEvent.objects.filter(order=o, type="link_rotated").count() == 1


def test_7_at_most_five_rotations_a_day(stocked):
    o = place((stocked, 1), email="g@example.test").order
    start = timezone.now()
    for i in range(5):
        at = start + timedelta(minutes=11 * i)
        with mock.patch("django.utils.timezone.now", return_value=at):
            assert resend_link(o.number, "g@example.test")
    with mock.patch("django.utils.timezone.now", return_value=start + timedelta(minutes=60)):
        assert resend_link(o.number, "g@example.test") is None  # the sixth, within 24 hours


def test_7_a_rotation_is_allowed_again_after_ten_minutes(stocked):
    o = place((stocked, 1), email="g@example.test").order
    assert resend_link(o.number, "g@example.test")
    assert resend_link(o.number, "g@example.test") is None
    later = timezone.now() + timedelta(minutes=11)
    with mock.patch("django.utils.timezone.now", return_value=later):
        assert resend_link(o.number, "g@example.test")


# 8 -----------------------------------------------------------------------------------------
def test_8_the_tracking_timeline_shows_customer_events_only(corder, staff):
    secret = [
        "review_flagged",
        "pin_failed",
        "payment_reversed",
        "credit_recorded",
        "manual_refund",
        "link_rotated",
        "option_switched",
        "payment_recorded",
        "pin_reset",
        "cancel_aborted",
    ]
    for kind in secret:
        add_event(corder, kind, reason="internal")
    types = {e["type"] for e in tracking_view(corder)["timeline"]}
    assert types == {"placed", "confirmed"}
    assert not types & set(secret) and types <= CUSTOMER_EVENTS


# 10 ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("amount", ["1e30", "NaN", "Infinity", "-1", "0", "99999999.999"])
def test_10_hostile_amounts_are_validation_errors(corder, staff, amount):
    with pytest.raises(ValidationFailed):
        ledger.record_staff_payment(corder, method="cash", amount=D(amount), actor=staff)
    with pytest.raises(ValidationFailed):
        ledger.record_staff_payment(corder, method="cash", amount=amount, actor=staff)


def test_10_a_counter_sale_may_exceed_the_online_caps(stocked, staff):
    o = create_counter_sale([QuoteItem(stocked.pk, 31)], CounterPayment("cash"), actor=staff)
    assert o.lines.get().qty == 31 and o.status == "delivered"
    assert_stock_ok()


# 12 ----------------------------------------------------------------------------------------
def test_12_hashes_are_blanked_90_days_after_a_final_status(stocked, staff):
    old = place((stocked, 1), ip="ip-old", session="s-old").order
    recent = place((stocked, 1), ip="ip-new", session="s-new").order
    open_order = place((stocked, 1), ip="ip-open", session="s-open").order
    now = timezone.now()
    Order.objects.filter(pk=old.pk).update(
        status="expired", expired_at=now - timedelta(days=91), expires_at=None
    )
    Order.objects.filter(pk=recent.pk).update(
        status="expired", expired_at=now - timedelta(days=89), expires_at=None
    )
    assert blank_hashes() == "blanked 1"
    for o, blank in ((old, True), (recent, False), (open_order, False)):
        o.refresh_from_db()
        assert (o.placed_ip_key == "" and o.placed_session_hash == "") is blank
    assert blank_hashes() == "blanked 0"


def test_12_the_blank_job_is_a_registered_tick_task():
    task = tick_registry.get_task("orders_blank_hashes")
    assert task is not None and task.every >= timedelta(hours=1) and task.max_age > task.every


# 13 ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "given", [FULLWIDTH, "12345", "1234567", "12 456", "abcdef", "", "\u0663" * 6]
)
def test_13_odd_pins_never_match_and_never_crash(given):
    assert pin_matches(1, 0, given) is False


def test_13_a_full_width_pin_counts_as_a_wrong_try(corder, staff):
    ledger.record_staff_payment(corder, method="cash", amount=corder.total, actor=staff)
    lifecycle.ready(corder, actor=staff)
    with pytest.raises(PinWrong):
        lifecycle.deliver(corder, actor=staff, pin=FULLWIDTH)
    corder.refresh_from_db()
    assert corder.pin_failures == 1


# 14 / 15 -----------------------------------------------------------------------------------
def test_14_a_reversal_fires_the_ledger_hook_before_the_reversal_hook(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("10"), actor=staff)
    calls: list[str] = []
    saved = hooks.registered_hooks()
    hooks.register_on_ledger_changed(lambda order: calls.append("ledger"))
    hooks.register_on_reversal(lambda order: calls.append("reversal"))
    try:
        ledger.reverse_staff_payment(
            row.pk, amount=D("10"), reason="typo", **panel(row.pk), actor=owner
        )
    finally:
        hooks.restore_hooks(saved)
    assert calls == ["ledger", "reversal"]


def test_15_collect_and_deliver_and_counter_sale_fire_the_ledger_hook(corder, staff, stocked):
    seen: list[int] = []
    saved = hooks.registered_hooks()
    hooks.register_on_ledger_changed(lambda order: seen.append(order.pk))
    try:
        lifecycle.ready(corder, actor=staff)
        lifecycle.collect_and_deliver(
            corder, actor=staff, method="cash", amount=corder.total, pin=pin(corder)
        )
        sale = create_counter_sale([QuoteItem(stocked.pk, 1)], CounterPayment("cash"), actor=staff)
    finally:
        hooks.restore_hooks(saved)
    assert seen == [corder.pk, sale.pk]


# 16 ----------------------------------------------------------------------------------------
def test_16_money_is_refused_while_a_payment_is_in_flight(corder, staff, in_flight):
    in_flight["busy"] = True
    with pytest.raises(PaymentInFlight):
        ledger.record_staff_payment(corder, method="cash", amount=D("5"), actor=staff)
    lifecycle.ready(corder, actor=staff)
    with pytest.raises(PaymentInFlight):
        lifecycle.collect_and_deliver(
            corder, actor=staff, method="cash", amount=corder.total, pin=pin(corder)
        )
    assert not corder.payments.exists()
    in_flight["busy"] = False
    ledger.record_staff_payment(corder, method="cash", amount=D("5"), actor=staff)


# 17 ----------------------------------------------------------------------------------------
def test_17_an_abort_keeps_the_original_confirmed_date(corder, staff, owner):
    ledger.record_staff_payment(corder, method="cash", amount=D("10.00"), actor=staff)
    corder.refresh_from_db()
    first = corder.confirmed_at
    Order.objects.filter(pk=corder.pk).update(confirmed_at=first - timedelta(days=3))
    lifecycle.start_cancel(corder, actor=owner, reason="customer asked")
    lifecycle.abort_cancel(corder, actor=owner, reason="changed mind")
    corder.refresh_from_db()
    assert corder.status == "confirmed"
    assert corder.confirmed_at == first - timedelta(days=3)


# 18 ----------------------------------------------------------------------------------------
def test_18_rejecting_an_order_with_money_flags_the_owner(stocked, staff):
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    paypal_in(o, "5.00")
    with pytest.raises(TransitionRefused):
        lifecycle.reject(o, actor=staff, reason="cannot supply")
    o.refresh_from_db()
    assert o.status == "new" and o.needs_review and o.review_reason == "reject_with_money"
    assert NotificationOutbox.objects.filter(dedupe_key__startswith=f"order-{o.pk}-review").exists()


def test_18_a_failed_reject_of_a_wrong_order_does_not_flag_it(stocked, staff):
    a = place((stocked, 2), option="A").order
    with pytest.raises(TransitionRefused):
        lifecycle.reject(a, actor=staff, reason="x")
    a.refresh_from_db()
    assert not a.needs_review


# 22 (T08) ----------------------------------------------------------------------------------
def test_json_roundtrip_of_a_grant_still_works():
    session: dict = {}
    tokens.set_grant(session, 5, "a" * 64)
    assert tokens.has_grant(json.loads(json.dumps(session)), 5, "a" * 64)
    assert rotate_token and mock and CustomerProfile
