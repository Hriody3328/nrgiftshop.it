"""Linking guest orders at login (plan-007 F15, S07, R2, R11, R23; T32, T33, T33b-f, T39)."""

from datetime import timedelta
from unittest import mock

import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth.signals import user_logged_in
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory
from django.utils import timezone, translation

from apps.accounts.models import CustomerProfile, User
from apps.accounts.services import grant_verified, revoke_verified
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders.models import Order, OrderEvent
from apps.orders.selectors import CUSTOMER_EVENTS
from apps.orders.services.linking import link_guest_orders
from apps.orders.tests.factories import make_order, make_payment
from apps.orders.tests.svc import make_customer, paypal_row

pytestmark = pytest.mark.django_db


def verified_customer(**kw) -> User:
    user = make_customer(**kw)
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def guest_order(user: User, **kw) -> Order:
    kw.setdefault("email", user.email)
    return make_order(**kw)


def is_verified(user: User) -> bool:
    return CustomerProfile.objects.get(user=user).verified


def delivered_paid(user: User) -> Order:
    order = guest_order(user, status="delivered")
    make_payment(order, amount="55.90")
    return order


def test_links_matching_online_guest_orders_only():
    user = verified_customer()
    mine = guest_order(user)
    other = make_order(email="someone@else.test")
    store = make_order(channel="store", email=None, delivery_method=None, payment_option=None)
    taken = make_order(email=user.email, user=make_customer())
    assert link_guest_orders(user) == 1
    for o in (mine, other, store, taken):
        o.refresh_from_db()
    assert mine.user_id == user.pk
    assert other.user_id is None and store.user_id is None
    assert taken.user_id != user.pk
    assert mine.placed_while_logged_in is False
    assert OrderEvent.objects.filter(order=mine, type="account_linked").count() == 1
    assert "account_linked" not in CUSTOMER_EVENTS


def test_second_login_links_nothing_and_log_has_a_count_only():
    user = verified_customer()
    guest_order(user)
    guest_order(user)
    assert link_guest_orders(user) == 2
    assert link_guest_orders(user) == 0
    row = ActivityLog.objects.get(action="customer.orders_linked")
    assert row.data == {"count": 2}


def test_needs_a_verified_email_address():
    user = make_customer()  # no EmailAddress row at all
    order = guest_order(user)
    assert link_guest_orders(user) == 0
    EmailAddress.objects.create(user=user, email=user.email, verified=False, primary=True)
    assert link_guest_orders(user) == 0
    order.refresh_from_db()
    assert order.user_id is None


def test_staff_user_is_never_linked(staff):
    EmailAddress.objects.create(user=staff, email=staff.email, verified=True, primary=True)
    order = make_order(email=staff.email)
    assert link_guest_orders(staff) == 0
    order.refresh_from_db()
    assert order.user_id is None


def test_linked_delivered_paid_order_makes_verified_and_queues_the_mail():
    user = verified_customer()
    delivered_paid(user)
    assert link_guest_orders(user) == 1
    assert is_verified(user)
    mails = NotificationOutbox.objects.filter(template="customer_verified")
    assert mails.count() == 1 and mails.get().dedupe_key == f"customer-verified-{user.pk}"
    assert user.email not in str(ActivityLog.objects.filter(action__startswith="customer."))


def test_linking_a_refused_order_never_revokes():
    user = verified_customer(verified=True)
    guest_order(user, status="delivery_refused")
    assert link_guest_orders(user) == 1
    assert is_verified(user)


def test_no_grant_after_a_revocation():  # T33b (R2a)
    user = verified_customer()
    grant_verified(user, "delivery")
    revoke_verified(user, "delivery refused")
    delivered_paid(user)
    assert link_guest_orders(user) == 1
    assert not is_verified(user)
    assert not NotificationOutbox.objects.filter(template="customer_verified").exists()


def test_no_grant_when_a_linked_order_was_charged_back():  # T33c (R2b)
    user = verified_customer()
    bad = guest_order(user, status="delivered")
    paypal_row(bad, "payment", "55.90")
    paypal_row(bad, "reversal", "55.90")
    delivered_paid(user)
    assert link_guest_orders(user) == 2
    assert not is_verified(user)


def test_no_grant_when_a_linked_order_is_under_review():  # T33d (R2c)
    user = verified_customer()
    order = delivered_paid(user)
    Order.objects.filter(pk=order.pk).update(needs_review=True)
    assert link_guest_orders(user) == 1
    assert not is_verified(user)


def test_a_delivered_order_without_real_money_does_not_grant():
    user = verified_customer()
    guest_order(user, status="delivered")
    assert link_guest_orders(user) == 1
    assert not is_verified(user)


def test_orders_older_than_24_months_are_not_linked():  # T33e
    user = verified_customer()
    old = guest_order(user)
    Order.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=731))
    fresh = guest_order(user)
    assert link_guest_orders(user) == 1
    old.refresh_from_db()
    fresh.refresh_from_db()
    assert old.user_id is None and fresh.user_id == user.pk


def test_a_linking_failure_never_breaks_the_login(client, caplog):  # T33e
    user = verified_customer()
    guest_order(user)
    with mock.patch(
        "apps.orders.account_signals.link_guest_orders", side_effect=RuntimeError("boom")
    ):
        client.force_login(user)  # sends user_logged_in
    assert "link_guest_orders failed" in caplog.text
    assert Order.objects.filter(user__isnull=True, email=user.email).count() == 1


def test_login_links_and_tells_the_customer():
    user = verified_customer()
    guest_order(user)
    guest_order(user)
    request = RequestFactory().get("/")
    request.session = {}
    request._messages = FallbackStorage(request)
    with translation.override("en"):
        user_logged_in.send(sender=User, request=request, user=user)
        assert Order.objects.filter(user=user).count() == 2
        assert [str(m) for m in request._messages] == ["We added 2 earlier orders to your account."]


def test_erasure_between_login_and_linking_links_nothing():  # T33f (R11)
    user = verified_customer()
    order = guest_order(user)
    stale = User.objects.get(pk=user.pk)  # what the login still holds
    User.objects.filter(pk=user.pk).update(is_active=False, erased_at=timezone.now())
    assert link_guest_orders(stale) == 0
    order.refresh_from_db()
    assert order.user_id is None


def test_customer_verified_mail_only_when_the_flag_changes():  # T39
    user = verified_customer(verified=True)
    delivered_paid(user)
    link_guest_orders(user)
    assert not NotificationOutbox.objects.filter(template="customer_verified").exists()


def test_linking_matches_the_email_case_insensitively():  # T32 ("stored lower")
    user = verified_customer()
    mixed = guest_order(user, email=user.email.lower())
    user.email = user.email.upper()  # what a login row could hold in mixed case
    assert link_guest_orders(user) == 1
    mixed.refresh_from_db()
    assert mixed.user_id == user.pk


def test_another_users_verified_address_never_links_orders():  # S07
    user = verified_customer()
    victim_order = make_order(email="victim@example.test")
    EmailAddress.objects.create(
        user=make_customer(), email="victim@example.test", verified=True, primary=True
    )
    assert link_guest_orders(user) == 0
    victim_order.refresh_from_db()
    assert victim_order.user_id is None
