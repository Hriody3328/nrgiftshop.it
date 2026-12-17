"""T17 keys part (R1): stale checks, then the one-time `form_key`, then the row, in one
transaction under the order lock."""

from decimal import Decimal
from uuid import uuid4

import pytest

from apps.audit.models import ActivityLog
from apps.orders.errors import PaymentRefused, StaleOrder, ValidationFailed
from apps.orders.models import MoneyFormKey, OrderCredit, OrderEvent, Payment
from apps.orders.services import ledger, lifecycle
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import confirmed_c, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def corder(owner, staff, variant):
    stock_up(owner, variant, 20)
    return confirmed_c(owner, staff, variant)  # total 50.00


@pytest.fixture
def cancelling(corder, staff, owner):
    """Cash 50 taken, cancel started: a manual `cancel` refund is allowed."""
    row = ledger.record_staff_payment(corder, method="cash", amount=D("50"), actor=staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    corder.refresh_from_db()
    assert corder.status == "cancelling"
    return corder, row


def refund(row, owner, amount="20", **over):
    args = {**panel(row.pk), **over}
    return ledger.record_manual_refund(
        row.pk, amount=D(amount), reason="x", reason_code="cancel", actor=owner, **args
    )


def test_a_double_submit_of_a_refund_writes_one_refund_and_one_credit(cancelling, owner):
    order, row = cancelling
    args = panel(row.pk)  # one GET, two POSTs (double tap / replay after re-auth)
    kw = {"amount": D("20"), "reason": "x", "reason_code": "cancel", "actor": owner}
    ledger.record_manual_refund(row.pk, **kw, **args)
    with pytest.raises(StaleOrder):
        ledger.record_manual_refund(row.pk, **kw, **args)
    assert Payment.objects.filter(order=order, kind="refund").count() == 1
    assert OrderCredit.objects.filter(order=order, reason="refund").count() == 1


def test_the_same_form_key_with_fresh_expected_values_is_already_done(cancelling, owner):
    order, row = cancelling
    key = uuid4()
    refund(row, owner, form_key=key)
    with pytest.raises(StaleOrder) as err:
        refund(row, owner, form_key=key)  # values are fresh, only the key is reused
    assert str(err.value) == "This was already done."
    assert Payment.objects.filter(order=order, kind="refund").count() == 1


@pytest.mark.parametrize("field", ["expected_balance", "expected_paid", "expected_row_left"])
def test_each_stale_refund_value_is_refused_without_burning_the_key(cancelling, owner, field):
    _order, row = cancelling
    live = panel(row.pk)
    with pytest.raises(StaleOrder) as err:
        refund(row, owner, **{field: live[field] + D("1")})
    assert str(err.value) == "The order changed since you opened it."
    assert not MoneyFormKey.objects.exists() and not Payment.objects.filter(kind="refund").exists()


def test_a_refusal_after_the_key_rolls_the_key_back(cancelling, owner):
    _order, row = cancelling
    key = uuid4()
    with pytest.raises(PaymentRefused):  # more than the row holds
        refund(row, owner, amount="50.01", form_key=key)
    with pytest.raises(ValidationFailed):  # bad reason code
        ledger.record_manual_refund(
            row.pk,
            amount=D("1"),
            reason="x",
            reason_code="nope",
            actor=owner,
            **{**panel(row.pk), "form_key": key},
        )
    assert not MoneyFormKey.objects.filter(key=key).exists()
    refund(row, owner, amount="20", form_key=key)  # the key is still usable
    assert MoneyFormKey.objects.get(key=key).action == "manual_refund"


def test_the_key_is_copied_into_the_event_and_the_activity_log(cancelling, owner):
    order, row = cancelling
    key = uuid4()
    refund(row, owner, form_key=key)
    event = OrderEvent.objects.get(order=order, type="manual_refund")
    assert event.data["form_key"] == str(key) and event.data["reason_code"] == "cancel"
    assert ActivityLog.objects.filter(
        action="order.manual_refund", data__form_key=str(key)
    ).exists()


def test_credit_guards_and_key(corder, owner):
    args = panel(corder)
    ledger.record_credit(corder, amount=D("10"), reason="gift", actor=owner, **args)
    with pytest.raises(StaleOrder):  # same page again
        ledger.record_credit(corder, amount=D("10"), reason="gift", actor=owner, **args)
    with pytest.raises(StaleOrder) as err:  # fresh values, old key
        ledger.record_credit(
            corder,
            amount=D("1"),
            reason="gift",
            actor=owner,
            **{**panel(corder), "form_key": args["form_key"]},
        )
    assert str(err.value) == "This was already done."
    assert OrderCredit.objects.filter(order=corder).count() == 1
    with pytest.raises(StaleOrder):
        ledger.record_credit(
            corder,
            amount=D("1"),
            reason="gift",
            actor=owner,
            **{**panel(corder), "expected_paid": D("9")},
        )
    assert MoneyFormKey.objects.get(key=args["form_key"]).action == "credit"
    ev = OrderEvent.objects.get(order=corder, type="credit_recorded")
    assert ev.data["form_key"] == str(args["form_key"])


def test_reversal_guards_and_key(corder, staff, owner):
    row = ledger.record_staff_payment(corder, method="cash", amount=D("30"), actor=staff)
    args = panel(row.pk)
    kw = {"amount": D("10"), "reason": "typo", "actor": owner}
    ledger.reverse_staff_payment(row.pk, **kw, **args)
    with pytest.raises(StaleOrder):
        ledger.reverse_staff_payment(row.pk, **kw, **args)
    with pytest.raises(StaleOrder):
        ledger.reverse_staff_payment(
            row.pk, **kw, **{**panel(row.pk), "expected_row_left": D("30")}
        )
    assert Payment.objects.filter(order=corder, kind="reversal").count() == 1
    assert MoneyFormKey.objects.get(key=args["form_key"]).action == "reverse"


def test_a_key_used_on_another_order_is_refused(cancelling, staff, owner, variant):
    _order, row = cancelling
    other = confirmed_c(owner, staff, variant, ip="ip-2", session="s-2", email="b2@x.test")
    key = uuid4()
    ledger.record_credit(
        other, amount=D("1"), reason="g", actor=owner, **{**panel(other), "form_key": key}
    )
    with pytest.raises(StaleOrder):
        refund(row, owner, form_key=key)
