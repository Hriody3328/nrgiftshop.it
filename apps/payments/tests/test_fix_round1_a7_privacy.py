"""Fix round 1 (A): L1 unlinked guest orders in the payments section, F2 failed webhooks block,
F6 outbox rows of an account without a verified email."""

import pytest
from allauth.account.models import EmailAddress
from django.utils import timezone

from apps.accounts import privacy_services as ps
from apps.notify.models import NotificationOutbox
from apps.payments.models import PayPalWebhookEvent, WebhookStatus
from apps.payments.tests.privacy_helpers import (
    attempt,
    pay_cash,
    pay_paypal,
    personal_order,
    verified_customer,
)

pytestmark = pytest.mark.django_db


def test_unlinked_guest_paypal_order_is_blanked_by_the_payments_section(variant):  # L1
    user = verified_customer()
    pay_cash(personal_order(user, variant))
    guest = personal_order(user, variant, user=None, status="expired")
    mine = attempt(guest, "expired", session_hash="GUESTSESSSENTINEL", paypal_order_id="PP-GUEST")
    hook = PayPalWebhookEvent.objects.create(
        event_id="WH-G", event_type="CHECKOUT.ORDER.APPROVED", resource_id="PP-GUEST",
        status=WebhookStatus.OK, raw_body=b"payer data", headers={"h": "v"},
    )  # fmt: skip
    assert ps.erase_customer(user).done
    mine.refresh_from_db()
    assert mine.session_hash == ""
    hook.refresh_from_db()
    assert hook.raw_body is None and hook.headers is None


def test_a_failed_webhook_for_the_subjects_capture_blocks(variant):  # F2
    user = verified_customer()
    pay_paypal(personal_order(user, variant), capture_id="CAP-FAILED")
    PayPalWebhookEvent.objects.create(
        event_id="WH-F", event_type="PAYMENT.CAPTURE.COMPLETED", resource_id="CAP-FAILED",
        status=WebhookStatus.FAILED,
    )  # fmt: skip
    assert "webhook_pending" in ps.erasure_blockers(user)
    result = ps.erase_customer(user)
    assert not result.done and "webhook_pending" in result.blockers


def test_outbox_rows_of_an_account_without_a_verified_email_are_erased(variant):  # F6
    user = verified_customer()
    EmailAddress.objects.filter(user=user).update(verified=False)
    pay_cash(personal_order(user, variant))
    mine = NotificationOutbox.objects.create(
        channel="email", to_address=user.email, template="order_confirmation",
        context={"name": "Maria Rossi"}, next_try_at=timezone.now(),
    )  # fmt: skip
    other = NotificationOutbox.objects.create(
        channel="email", to_address="stranger@example.test", template="order_confirmation",
        context={}, next_try_at=timezone.now(),
    )  # fmt: skip
    assert ps.erase_customer(user).done
    assert not NotificationOutbox.objects.filter(pk=mine.pk).exists()
    assert NotificationOutbox.objects.filter(pk=other.pk).exists()


def test_guest_orders_stay_matched_by_the_verified_email_only(variant):  # F6 (no widening)
    user = verified_customer()
    EmailAddress.objects.filter(user=user).update(verified=False)
    pay_cash(personal_order(user, variant))
    guest = personal_order(user, variant, user=None, status="expired")
    assert ps.erase_customer(user).done
    guest.refresh_from_db()
    assert guest.name == "Maria Rossi"
