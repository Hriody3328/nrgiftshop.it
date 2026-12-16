"""The QR pay token and the session pay grant (T02, T46, A11)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.orders import tokens
from apps.orders.errors import PaymentRefused, PermissionDeniedError
from apps.orders.models import Order, OrderEvent
from apps.orders.services import pay_token as pt
from apps.orders.tests.svc import make_customer
from apps.payments.errors import OrderNotFound
from apps.payments.models import AttemptStatus, PaymentAttempt
from apps.payments.services import attempts
from apps.payments.services.attempts import Access
from apps.payments.tests.helpers import balance_order, new_a, script_paid

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def ready_order(owner, staff, stocked):
    return balance_order(owner, staff, stocked, ready=True)


def fresh(order: Order) -> Order:
    return Order.objects.get(pk=order.pk)


def test_issue_stores_only_the_hash_and_expires_in_15_minutes(ready_order, staff):
    raw = pt.issue_pay_token(ready_order, actor=staff)
    order = fresh(ready_order)
    assert order.pay_token_hash == tokens.hash_token(raw) and raw not in order.pay_token_hash
    delta = order.pay_token_expires_at - timezone.now()
    assert timedelta(minutes=14) < delta <= timedelta(minutes=15)
    assert order.pay_token_used_at is None
    assert OrderEvent.objects.filter(order=order, type="pay_token_issued").exists()
    assert raw not in str(list(OrderEvent.objects.filter(order=order).values("data", "reason")))


def test_issue_rules(owner, staff, stocked, ready_order):
    confirmed = balance_order(owner, staff, stocked)  # Confirmed, not Shipped or Ready
    with pytest.raises(PaymentRefused):
        pt.issue_pay_token(confirmed, actor=staff)
    with pytest.raises(PermissionDeniedError):
        pt.issue_pay_token(ready_order, actor=make_customer())
    assert pt.issue_pay_token(ready_order, actor=owner)


def test_issue_needs_a_balance(ready_order, staff):
    from apps.orders.services import ledger

    ledger.record_staff_payment(ready_order, method="cash", amount=ready_order.total, actor=staff)
    with pytest.raises(PaymentRefused):
        pt.issue_pay_token(ready_order, actor=staff)


def test_verify_is_exact_expiring_and_single_use(ready_order, staff):
    raw = pt.issue_pay_token(ready_order, actor=staff)
    order = fresh(ready_order)
    assert pt.verify_pay_token(order, raw)
    for bad in ("", "x", raw + "a", None, 5):
        assert not pt.verify_pay_token(order, bad)
    pt.mark_pay_token_used(order)
    pt.mark_pay_token_used(order)  # idempotent
    used = fresh(ready_order)
    assert used.pay_token_used_at is not None and not pt.verify_pay_token(used, raw)
    assert OrderEvent.objects.filter(order=order, type="pay_token_used").count() == 1


def test_expired_token_fails(ready_order, staff):
    raw = pt.issue_pay_token(ready_order, actor=staff)
    Order.objects.filter(pk=ready_order.pk).update(
        pay_token_expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert not pt.verify_pay_token(fresh(ready_order), raw)


def test_a_new_token_replaces_the_old_one_and_clears_used(ready_order, staff):
    first = pt.issue_pay_token(ready_order, actor=staff)
    pt.mark_pay_token_used(ready_order)
    second = pt.issue_pay_token(ready_order, actor=staff)
    order = fresh(ready_order)
    assert order.pay_token_used_at is None
    assert pt.verify_pay_token(order, second) and not pt.verify_pay_token(order, first)


def grant(order: Order, session: dict) -> None:
    pt.set_pay_grant(session, order.pk, order.pay_token_hash, order.pay_token_expires_at)


def test_t46_pay_grant_lifecycle_and_it_is_never_a_view_grant(ready_order, staff):
    pt.issue_pay_token(ready_order, actor=staff)
    order = fresh(ready_order)
    session: dict = {}
    assert not pt.has_pay_grant(session, order)
    grant(order, session)
    assert pt.has_pay_grant(session, order)
    assert tokens.GRANT_KEY not in session
    assert not tokens.has_grant(session, order.pk, order.access_token_hash, order.token_expires_at)
    pt.mark_pay_token_used(order)  # used: the grant dies
    assert not pt.has_pay_grant(session, fresh(ready_order))


def test_pay_grant_dies_with_a_reissued_token_or_expiry(ready_order, staff):
    pt.issue_pay_token(ready_order, actor=staff)
    session: dict = {}
    grant(fresh(ready_order), session)
    pt.issue_pay_token(ready_order, actor=staff)  # another QR
    assert not pt.has_pay_grant(session, fresh(ready_order))
    grant(fresh(ready_order), session)
    assert pt.has_pay_grant(session, fresh(ready_order))
    assert not pt.has_pay_grant(session, Order(pk=ready_order.pk + 999))  # another order
    session["pay_grants"][str(ready_order.pk)][1] = int(timezone.now().timestamp()) - 1
    assert not pt.has_pay_grant(session, fresh(ready_order))


def test_pay_grant_cannot_outlive_the_token(ready_order, staff):
    pt.issue_pay_token(ready_order, actor=staff)
    order = fresh(ready_order)
    session: dict = {}
    pt.set_pay_grant(
        session, order.pk, order.pay_token_hash, order.pay_token_expires_at + timedelta(hours=1)
    )
    assert not pt.has_pay_grant(session, order)


# --- T02: what a pay grant may do ------------------------------------------------------------
def test_t02_a_pay_grant_cannot_start_a_full_or_deposit_attempt(stocked):
    order = new_a(stocked)
    with pytest.raises(OrderNotFound):
        attempts.create_attempt(order.number, "full", access=Access.PAY)
    assert not PaymentAttempt.objects.exists()


def test_t02_a_pay_grant_needs_a_live_token(ready_order, staff):
    with pytest.raises(OrderNotFound):  # no token was ever issued
        attempts.create_attempt(ready_order.number, "balance", access=Access.PAY)
    pt.issue_pay_token(ready_order, actor=staff)
    Order.objects.filter(pk=ready_order.pk).update(
        pay_token_expires_at=timezone.now() - timedelta(seconds=1)
    )
    with pytest.raises(OrderNotFound):
        attempts.create_attempt(ready_order.number, "balance", access=Access.PAY)


def test_unknown_order_number_is_not_found():
    with pytest.raises(OrderNotFound):
        attempts.create_attempt("NR-0000-000000", "balance", access=Access.VIEW)


def test_pay_grant_pays_the_balance_marks_the_token_used_and_is_not_upgraded(ready_order, staff):
    pt.issue_pay_token(ready_order, actor=staff)
    order = fresh(ready_order)
    session: dict = {}
    grant(order, session)
    paypal_id = attempts.create_attempt(
        order.number, "balance", access=Access.PAY, grant_expires_at=order.pay_token_expires_at
    )
    att = PaymentAttempt.objects.get(paypal_order_id=paypal_id)
    assert att.via_pay_token and att.expires_at <= order.pay_token_expires_at
    script_paid(att)
    result = attempts.capture_attempt(paypal_id, access=Access.PAY, session=session)
    assert result.result == "paid" and result.balance_due == 0
    assert fresh(ready_order).pay_token_used_at is not None
    assert tokens.GRANT_KEY not in session  # A11: a pay grant never becomes a view grant
    assert not pt.has_pay_grant(session, fresh(ready_order))
    assert PaymentAttempt.objects.get(pk=att.pk).status == AttemptStatus.CAPTURED
