"""The ledger writers and the confirm rules: T12-T13, T16-T17, V10, V13, V14, O7, O9."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.orders import hooks
from apps.orders.errors import (
    PaymentRefused,
    PermissionDeniedError,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import Order, OrderCredit, OrderEvent, Payment
from apps.orders.selectors import balance
from apps.orders.services import ledger, lifecycle
from apps.orders.services.review import clear_review, flag_review
from apps.orders.tests.factories import make_order
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import (
    assert_stock_ok,
    confirmed_c,
    make_customer,
    paypal_in,
    paypal_row,
    place,
    stock_up,
)
from apps.shop.models import ShopSettings

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 20)
    return variant


def A(stocked, **kw):
    return place((stocked, 2), option="A", **kw).order  # total 55.90


# --- auto confirm (V10) --------------------------------------------------------------------
def test_a_order_is_confirmed_only_by_a_full_verified_paypal_payment(stocked):
    o = A(stocked)
    paypal_in(o, "55.89")
    assert o.status == "new"
    paypal_in(o, "0.01")
    assert o.status == "confirmed" and o.expires_at is None and o.confirmed_at
    assert OrderEvent.objects.filter(order=o, type="auto_confirmed").count() == 1
    assert_stock_ok()


def test_t12_credit_equal_to_total_never_confirms(stocked):
    o = A(stocked)
    OrderCredit.objects.create(order=o, amount=o.total, reason="x")  # even written directly
    from apps.orders.services._common import lock_order

    with transaction.atomic():
        hooks.fire_on_ledger_changed(lock_order(o.pk))
    o.refresh_from_db()
    assert o.status == "new"


def test_t12_staff_money_never_confirms_and_is_refused_on_new_orders(stocked, staff):
    o = A(stocked)
    with pytest.raises(PaymentRefused):  # T13
        ledger.record_staff_payment(o, method="cash", amount=D("10"), actor=staff)
    assert Payment.objects.filter(order=o).count() == 0


def test_t12e_capture_then_reversal_is_not_confirmed(stocked):
    o = A(stocked)
    first = paypal_row(o, "payment", o.total)
    paypal_row(o, "reversal", o.total)
    first.refresh_from_db()
    from apps.orders.services._common import lock_order

    with transaction.atomic():
        hooks.fire_on_ledger_changed(lock_order(o.pk))
    o.refresh_from_db()
    assert o.status == "new" and balance(o).paypal_net == 0


def test_t12f_owner_credit_on_a_new_order_is_refused(stocked, owner):
    o = A(stocked)
    with pytest.raises(PaymentRefused):
        ledger.record_credit(o, amount=D("5"), reason="goodwill", **panel(o), actor=owner)
    assert OrderCredit.objects.count() == 0


def test_review_flag_blocks_auto_confirm_until_the_owner_clears_it(stocked, owner, staff):
    o = A(stocked)
    flag_review(o, "odd payment")
    paypal_in(o, o.total)
    assert o.status == "new" and o.needs_review
    with pytest.raises(PermissionDeniedError):
        clear_review(o, actor=staff, reason="checked")
    clear_review(o, actor=owner, reason="checked")
    o.refresh_from_db()
    assert o.status == "confirmed" and not o.needs_review
    assert not Payment.objects.exclude(method="paypal").exists()  # clearing writes no money


def test_t12b_b_with_deposit_equal_to_total_stays_new_until_staff_confirms(stocked, staff):
    ShopSettings.objects.filter(pk=1).update(deposit_full_below=D("1000.00"))
    buyer = make_customer()
    o = place((stocked, 2), option="B", delivery="pickup", user=buyer).order
    assert o.deposit_amount == o.total
    paypal_in(o, o.total)
    assert o.status == "new"
    lifecycle.confirm_b(o, actor=staff)
    o.refresh_from_db()
    assert o.status == "confirmed"


def test_t12c_c_paid_through_balance_stays_new(stocked, staff):
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    paypal_in(o, o.total)
    assert o.status == "new"


def test_t12d_staff_cannot_confirm_b_one_cent_short_of_the_deposit(stocked, staff):
    buyer = make_customer()
    o = place((stocked, 2), option="B", delivery="pickup", user=buyer).order
    paypal_in(o, o.deposit_amount - D("0.01"))
    with pytest.raises(TransitionRefused):
        lifecycle.confirm_b(o, actor=staff)
    paypal_in(o, "0.01")
    lifecycle.confirm_b(o, actor=staff)
    o.refresh_from_db()
    assert o.status == "confirmed"


def test_staff_cannot_confirm_a_and_a_cannot_be_confirmed_as_b_or_c(stocked, staff):
    o = A(stocked)
    with pytest.raises(TransitionRefused):
        lifecycle.confirm_c(o, actor=staff)
    with pytest.raises(TransitionRefused):
        lifecycle.confirm_b(o, actor=staff)


def test_t21b_deposit_received_sets_the_long_window_once_without_a_flag(stocked, staff):
    buyer = make_customer()
    o = place((stocked, 2), option="B", delivery="pickup", user=buyer).order
    short = o.expires_at
    paypal_in(o, o.deposit_amount)
    assert o.expires_at > short and not o.needs_review
    long_window = o.expires_at
    paypal_in(o, "1.00")  # a second row must not move the window
    assert o.expires_at == long_window
    assert OrderEvent.objects.filter(order=o, type="deposit_received").count() == 1


def test_confirm_c_refuses_an_expired_window_and_own_orders(stocked, staff, owner):
    buyer = make_customer(verified=True)
    o = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    Order.objects.filter(pk=o.pk).update(expires_at="2000-01-01T00:00Z")
    with pytest.raises(TransitionRefused):
        lifecycle.confirm_c(o, actor=staff)
    mine = make_order(
        user=staff,
        payment_option="C",
        delivery_method="pickup",
        expires_at=timezone.now() + timedelta(hours=1),
    )
    with pytest.raises(PermissionDeniedError):
        lifecycle.confirm_c(mine, actor=staff)


# --- staff payments, credits, reversals ------------------------------------------------------
@pytest.fixture
def corder(owner, staff, stocked):
    return confirmed_c(owner, staff, stocked)  # total 50.00, pickup, confirmed


def test_staff_payment_rules(corder, staff, owner):
    with pytest.raises(PaymentRefused):
        ledger.record_staff_payment(corder, method="cash", amount=D("50.01"), actor=staff)
    with pytest.raises(ValidationFailed) as bad_amount:
        ledger.record_staff_payment(corder, method="cash", amount=D("1.005"), actor=staff)
    assert "amount" in bad_amount.value.errors
    with pytest.raises(ValidationFailed) as no_ref:
        ledger.record_staff_payment(corder, method="bank_transfer", amount=D("5"), actor=staff)
    assert "reference" in no_ref.value.errors
    with pytest.raises(ValidationFailed):
        ledger.record_staff_payment(
            corder, method="card_terminal", amount=D("5"), reference=" ", actor=staff
        )
    with pytest.raises(PaymentRefused):
        ledger.record_staff_payment(corder, method="paypal", amount=D("5"), actor=staff)
    with pytest.raises(TypeError):
        ledger.record_staff_payment(corder, method="cash", amount=5.0, actor=staff)  # type: ignore[arg-type]
    row = ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    assert row.recorded_by_id == staff.pk and balance(corder).balance == D("30.00")
    ledger.record_staff_payment(
        corder, method="bank_transfer", amount=D("30"), reference="CRO123", actor=owner
    )
    assert balance(corder).balance == 0
    with pytest.raises(PaymentRefused):  # nothing left to pay
        ledger.record_staff_payment(corder, method="cash", amount=D("1"), actor=staff)


def test_bank_reference_is_unique(corder, staff):
    ledger.record_staff_payment(
        corder, method="bank_transfer", amount=D("5"), reference="REF-1", actor=staff
    )
    with pytest.raises(PaymentRefused):
        ledger.record_staff_payment(
            corder, method="bank_transfer", amount=D("5"), reference="REF-1", actor=staff
        )


def test_staff_cannot_take_money_on_their_own_order(staff):
    o = make_order(user=staff, status="confirmed", payment_option="C", delivery_method="pickup")
    with pytest.raises(PermissionDeniedError):
        ledger.record_staff_payment(o, method="cash", amount=D("5"), actor=staff)


def test_payment_rows_cannot_be_updated_or_deleted(corder, staff):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("5"), actor=staff)
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.filter(pk=row.pk).update(amount=D("1"))
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.filter(pk=row.pk).delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        OrderCredit.objects.create(order=corder, amount=D("1"), reason="r")
        connection.cursor().execute("UPDATE orders_ordercredit SET amount = 2")


def test_reversal_rules(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("20"), actor=staff)
    with pytest.raises(PermissionDeniedError):
        ledger.reverse_staff_payment(
            row.pk, amount=D("5"), reason="typo", **panel(row.pk), actor=staff
        )
    with pytest.raises(PaymentRefused):
        ledger.reverse_staff_payment(
            row.pk, amount=D("20.01"), reason="typo", **panel(row.pk), actor=owner
        )
    rev = ledger.reverse_staff_payment(
        row.pk, amount=D("15"), reason="typo", **panel(row.pk), actor=owner
    )
    assert rev.kind == "reversal" and rev.related_payment_id == row.pk
    assert balance(corder).paid == D("5.00")
    with pytest.raises(PaymentRefused):  # only 5.00 of the row is left
        ledger.reverse_staff_payment(
            row.pk, amount=D("5.01"), reason="typo", **panel(row.pk), actor=owner
        )
    ledger.reverse_staff_payment(
        row.pk, amount=D("5.00"), reason="typo", **panel(row.pk), actor=owner
    )
    assert balance(corder).paid == 0


def test_owner_cannot_reverse_a_paypal_row(stocked, owner):
    o = A(stocked)
    paypal_in(o, o.total)
    row = Payment.objects.get(order=o, method="paypal")
    with pytest.raises(PaymentRefused):
        ledger.reverse_staff_payment(
            row.pk, amount=D("1"), reason="no", **panel(row.pk), actor=owner
        )
    with pytest.raises(PaymentRefused):
        ledger.record_manual_refund(
            row.pk, amount=D("1"), reason="no", reason_code="late", **panel(row.pk), actor=owner
        )


def test_t17_balance_formula_over_every_row_kind(stocked):
    o = A(stocked)  # total 55.90
    paypal_row(o, "payment", "30.00")
    paypal_row(o, "refund", "5.00")
    paypal_row(o, "reversal", "3.00")
    paypal_row(o, "reinstatement", "1.00")
    Payment.objects.create(order=o, kind="payment", method="cash", amount=D("10.00"))
    OrderCredit.objects.create(order=o, amount=D("4.90"), reason="c")
    b = balance(o)
    assert b.paid == D("33.00") and b.paypal_net == D("23.00")
    assert b.credits == D("4.90") and b.amount_due == D("51.00")
    assert b.balance == D("18.00") and b.status == "partial"


@pytest.mark.parametrize(
    ("paid", "credit", "status"),
    [(0, 0, "unpaid"), (55.90, 0, "paid"), (60, 0, "overpaid"), (0, 55.90, "settled")],
)
def test_payment_status_is_computed(stocked, paid, credit, status):
    o = A(stocked)
    if paid:
        Payment.objects.create(order=o, kind="payment", method="cash", amount=D(str(paid)))
    if credit:
        OrderCredit.objects.create(order=o, amount=D(str(credit)), reason="c")
    assert balance(o).status == status


def test_credits_cannot_exceed_the_total(corder, owner, staff):
    with pytest.raises(PermissionDeniedError):
        ledger.record_credit(corder, amount=D("1"), reason="x", **panel(corder), actor=staff)
    ledger.record_credit(corder, amount=D("49.99"), reason="goodwill", **panel(corder), actor=owner)
    with pytest.raises(PaymentRefused):
        ledger.record_credit(
            corder, amount=D("0.02"), reason="goodwill", **panel(corder), actor=owner
        )
    ledger.record_credit(corder, amount=D("0.01"), reason="goodwill", **panel(corder), actor=owner)
    assert balance(corder).balance == 0


def test_manual_refund_writes_an_equal_credit_and_keeps_the_balance(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("50"), actor=staff)
    Order.objects.filter(pk=corder.pk).update(status="cancelled")  # `late` needs a final status
    ledger.record_manual_refund(
        row.pk, amount=D("20"), reason="returned", reason_code="late", **panel(row.pk), actor=owner
    )
    b = balance(corder)
    assert (b.paid, b.credits, b.balance) == (D("30.00"), D("20.00"), D("0.00"))
    with pytest.raises(PaymentRefused):  # more than what is left of the row
        ledger.record_manual_refund(
            row.pk, amount=D("30.01"), reason="x", reason_code="late", **panel(row.pk), actor=owner
        )
    assert_stock_ok()
