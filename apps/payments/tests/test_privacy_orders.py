"""plan-007 T42, T42b, T46: the erasure blockers (each blocks, nothing changes), the voiding of
CREATED attempts, the blanked webhook bodies and staff alerts, and unlinked guest orders."""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import privacy_services as ps
from apps.accounts.models import User
from apps.notify.models import NotificationOutbox
from apps.orders.models import CustomerReturn, Order
from apps.orders.tests.factories import make_order
from apps.payments.models import (
    PaymentAttempt,
    PayPalWebhookEvent,
    RefundAttempt,
    WebhookStatus,
)
from apps.payments.tests.privacy_helpers import (
    attempt,
    credit,
    event,
    pay_cash,
    pay_paypal,
    personal_order,
    verified_customer,
)

pytestmark = pytest.mark.django_db


def assert_blocked(user: User, code: str) -> None:
    """The preview lists `code`, the erase refuses with it, and no row changed."""
    assert code in ps.erasure_blockers(user)
    result = ps.erase_customer(user)
    assert not result.done and code in result.blockers
    assert result.counts == {}
    user.refresh_from_db()
    assert user.erased_at is None and user.is_active
    assert not Order.objects.filter(user=user, name="").exists()


def test_clean_customer_has_no_blockers(variant):
    user = verified_customer()
    pay_cash(personal_order(user, variant))
    assert ps.erasure_blockers(user) == []


@pytest.mark.parametrize("status", ["new", "confirmed", "shipped", "ready_for_pickup"])
def test_open_order_blocks(variant, status):
    user = verified_customer()
    personal_order(user, variant, status=status)
    assert_blocked(user, "open_order")


def test_needs_review_blocks(variant):
    user = verified_customer()
    pay_cash(personal_order(user, variant, needs_review=True))
    assert_blocked(user, "under_review")


def test_delivered_inside_the_return_window_blocks_and_outside_does_not(variant):
    user = verified_customer()
    order = personal_order(user, variant, delivered_at=timezone.now() - timedelta(days=29))
    pay_cash(order)
    assert_blocked(user, "return_window")
    Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now() - timedelta(days=31))
    assert ps.erasure_blockers(user) == []


@pytest.mark.parametrize("status", ["capturing", "pending"])
def test_payment_in_flight_blocks_through_the_orders_hook(variant, status):
    user = verified_customer()
    order = personal_order(user, variant)
    pay_cash(order)
    attempt(order, status)
    assert_blocked(user, "payment_in_flight")


def test_pending_refund_blocks_as_in_flight(variant):
    user = verified_customer()
    order = personal_order(user, variant)
    capture = pay_paypal(order)
    RefundAttempt.objects.create(order=order, capture=capture, amount=1, reason="late")
    assert_blocked(user, "payment_in_flight")


@pytest.mark.parametrize("status", ["cancelled", "expired", "rejected"])
def test_paid_order_that_is_not_delivered_holds_money(variant, status):
    # plan-012: a Returned order no longer holds money (a changed-mind return keeps the
    # shipping, which would block erasure forever); open returns block as `open_return`.
    user = verified_customer()
    pay_cash(personal_order(user, variant, status=status))
    assert_blocked(user, "money_held")


def test_negative_balance_holds_money(variant):
    user = verified_customer()
    order = personal_order(user, variant)
    pay_cash(order, order.total + 10)
    assert_blocked(user, "money_held")


def test_refused_delivery_with_deposit_refund_holds_money_but_keep_does_not(variant):
    user = verified_customer()
    order = personal_order(user, variant, status="delivery_refused", delivered_at=None)
    pay_cash(order, 20)
    credit(order, order.total - 20)  # the credit closes the balance; the deposit is still owed
    event(order, "delivery_refused", deposit="keep")
    assert ps.erasure_blockers(user) == []
    event(order, "delivery_refused", deposit="refund")
    assert_blocked(user, "money_held")


def test_delivered_with_a_balance_is_due(variant):
    user = verified_customer()
    order = personal_order(user, variant)
    pay_cash(order, order.total - 10)
    assert_blocked(user, "money_due")


def test_a_partly_returned_order_with_a_balance_is_still_due(variant):
    user = verified_customer()
    order = personal_order(user, variant, status="partially_returned")
    pay_cash(order, order.total - 10)
    assert_blocked(user, "money_due")


@pytest.mark.parametrize(("days", "blocked"), [(179, True), (181, False)])
def test_paypal_claim_window(variant, days, blocked):
    user = verified_customer()
    pay_paypal(personal_order(user, variant), days_old=days)
    assert ("paypal_claim_window" in ps.erasure_blockers(user)) is blocked
    if blocked:
        assert_blocked(user, "paypal_claim_window")


def test_needs_owner_attempt_blocks(variant):
    user = verified_customer()
    order = personal_order(user, variant)
    pay_cash(order)
    attempt(order, "needs_owner")
    assert_blocked(user, "payment_unresolved")


def test_unknown_refund_blocks_even_with_finished_at_set(variant):
    user = verified_customer()
    order = personal_order(user, variant)
    capture = pay_paypal(order)
    RefundAttempt.objects.create(
        order=order, capture=capture, amount=1, reason="late", status="unknown",
        finished_at=timezone.now(),
    )  # fmt: skip
    assert_blocked(user, "refund_in_flight")


@pytest.mark.parametrize("status", [WebhookStatus.RECEIVED, WebhookStatus.ERROR])
def test_unprocessed_webhook_for_the_subjects_capture_blocks(variant, status):
    user = verified_customer()
    pay_paypal(personal_order(user, variant), capture_id="CAP-MINE")
    PayPalWebhookEvent.objects.create(
        event_id="WH-1", event_type="PAYMENT.CAPTURE.COMPLETED", resource_id="CAP-MINE",
        status=status,
    )  # fmt: skip
    assert_blocked(user, "webhook_pending")


def test_webhook_for_another_capture_does_not_block(variant):
    user = verified_customer()
    pay_paypal(personal_order(user, variant), capture_id="CAP-MINE")
    PayPalWebhookEvent.objects.create(
        event_id="WH-2", event_type="x", resource_id="CAP-OTHER", status="received"
    )
    assert "webhook_pending" not in ps.erasure_blockers(user)


def test_blocker_codes_come_in_the_fixed_order(variant):
    user = verified_customer()
    order = personal_order(user, variant, status="confirmed", needs_review=True)
    attempt(order, "needs_owner")
    codes = ps.erasure_blockers(user)
    assert codes == [c for c in ps.BLOCKER_CODES if c in codes]
    assert len(codes) == len(set(codes))
    assert {"open_order", "under_review", "payment_unresolved"} <= set(codes)


def test_erase_voids_created_attempts_blanks_webhooks_and_alert_names(variant):  # T42b
    user = verified_customer()
    order = personal_order(user, variant)
    created = attempt(order, "created", session_hash="ATTSESSSENTINEL")
    capture = pay_paypal(order, capture_id="CAP-ERASE")
    ok = PayPalWebhookEvent.objects.create(
        event_id="WH-OK", event_type="x", resource_id="CAP-ERASE", status="ok",
        raw_body=b"payer name", headers={"h": "v"},
    )  # fmt: skip
    other = PayPalWebhookEvent.objects.create(
        event_id="WH-OTHER", event_type="x", resource_id="CAP-ELSE", status="ok", raw_body=b"x"
    )
    alert = NotificationOutbox.objects.create(
        channel="email", to_address="owner@example.test", template="order_new_alert",
        context={"number": order.number, "name": "Maria Rossi", "total": "55.90"},
        next_try_at=timezone.now(),
    )  # fmt: skip
    unrelated = NotificationOutbox.objects.create(
        channel="email", to_address="owner@example.test", template="order_new_alert",
        context={"number": "NR-0000-000000", "name": "Someone Else"}, next_try_at=timezone.now(),
    )  # fmt: skip
    assert capture.pk
    assert ps.erase_customer(user).done
    created.refresh_from_db()
    assert created.status == "voided" and created.session_hash == ""
    ok.refresh_from_db()
    assert ok.raw_body is None and ok.headers is None
    other.refresh_from_db()
    assert bytes(other.raw_body) == b"x"
    alert.refresh_from_db()
    assert alert.context["name"] == "" and alert.context["total"] == "55.90"
    unrelated.refresh_from_db()
    assert unrelated.context["name"] == "Someone Else"
    assert PaymentAttempt.objects.filter(order=order).count() == 1  # kept (money trail)


def test_unlinked_guest_orders_with_the_same_email_are_anonymised(variant):  # T46
    user = verified_customer()
    pay_cash(personal_order(user, variant))
    guest = personal_order(user, variant, user=None, email=user.email.upper().lower())
    pay_cash(guest)
    stranger = personal_order(user, variant, user=None, email="stranger@example.test")
    store = make_order(channel="store", email=None, delivery_method=None, payment_option=None,
                       user=None, status="delivered", name="Walk-in")  # fmt: skip
    assert ps.erase_customer(user).done
    guest.refresh_from_db()
    assert guest.name == "" and guest.email == f"erased-{guest.pk}@erased.invalid"
    assert guest.user_id is None
    stranger.refresh_from_db()
    assert stranger.name == "Maria Rossi" and stranger.email == "stranger@example.test"
    store.refresh_from_db()
    assert store.name == "Walk-in" and store.email is None


def test_guest_orders_are_not_matched_without_a_verified_email(variant):
    user = verified_customer()
    from allauth.account.models import EmailAddress

    EmailAddress.objects.filter(user=user).update(verified=False)
    pay_cash(personal_order(user, variant))
    guest = personal_order(user, variant, user=None, status="confirmed")
    assert "open_order" not in ps.erasure_blockers(user)
    assert ps.erase_customer(user).done
    guest.refresh_from_db()
    assert guest.name == "Maria Rossi"


def test_the_export_holds_both_notes_of_a_return(variant):
    user = verified_customer()
    order = personal_order(user, variant)
    CustomerReturn.objects.create(
        order=order,
        status="approved",
        origin="portal",
        reason="other",
        customer_note="MINE",
        staff_note="SHOPNOTE",
        entry_key=uuid.uuid4(),
    )
    row = ps.export_personal_data(user)["orders"]["orders"][0]["returns"][0]
    assert (row["your_note"], row["staff_note"]) == ("MINE", "SHOPNOTE")
