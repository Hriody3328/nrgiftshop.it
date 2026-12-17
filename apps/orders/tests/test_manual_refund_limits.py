"""T17 limits (R5): manual refund reason codes, in-flight, row left, overpaid part; reversal."""

from decimal import Decimal

import pytest

from apps.orders import hooks
from apps.orders.errors import PaymentInFlight, PaymentRefused, ValidationFailed
from apps.orders.models import Order, Payment
from apps.orders.services import ledger, lifecycle
from apps.orders.services.ledger import allowed_refund_codes
from apps.orders.tests.money_args import panel
from apps.orders.tests.svc import confirmed_c, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def corder(owner, staff, variant):
    stock_up(owner, variant, 20)
    return confirmed_c(owner, staff, variant)  # total 50.00


@pytest.fixture
def in_flight():
    saved = hooks.registered_hooks()
    state = {"busy": False}
    hooks.register_has_payment_in_flight(lambda order: state["busy"])
    yield state
    hooks.restore_hooks(saved)


def refund(row, owner, code, amount="10"):
    return ledger.record_manual_refund(
        row.pk,
        amount=D(amount),
        reason="x",
        reason_code=code,
        actor=owner,
        **panel(row.pk),
    )


def paid_row(corder, staff, amount="50"):
    return ledger.record_staff_payment(corder, method="cash", amount=D(amount), actor=staff)


def set_status(order, status):
    Order.objects.filter(pk=order.pk).update(status=status)


@pytest.mark.parametrize(
    ("status", "paid", "due", "codes"),
    [
        ("confirmed", "50", "50", ()),
        ("shipped", "50", "50", ()),
        ("ready_for_pickup", "50", "50", ()),
        ("confirmed", "60", "50", ("correction",)),
        ("cancelling", "50", "50", ("cancel",)),
        ("cancelling", "55", "50", ("cancel", "correction")),
        ("delivery_refused", "50", "50", ("refused",)),
        ("returned", "50", "50", ()),
        ("rejected", "50", "50", ("late",)),
        ("cancelled", "50", "50", ("late",)),
        ("expired", "0", "50", ("late",)),
        ("delivered", "50", "50", ()),
        ("delivered", "70", "50", ("correction",)),
    ],
)
def test_allowed_refund_codes(status, paid, due, codes):
    assert allowed_refund_codes(status, D(paid), D(due)) == codes


def test_a_manual_refund_on_a_live_confirmed_order_is_refused(corder, staff, owner):
    row = paid_row(corder, staff)
    for code in ("cancel", "refused", "late", "correction"):
        with pytest.raises(PaymentRefused):
            refund(row, owner, code)
    assert not Payment.objects.filter(kind="refund").exists()


def test_cancel_code_works_on_cancelling_and_a_wrong_code_is_refused(corder, staff, owner):
    row = paid_row(corder, staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    for wrong in ("refused", "late", "correction"):
        with pytest.raises(PaymentRefused):
            refund(row, owner, wrong, "5")
    refund(row, owner, "cancel", "5")
    assert Payment.objects.filter(kind="refund").count() == 1


def test_refused_and_late_codes_follow_the_status(corder, staff, owner):
    row = paid_row(corder, staff)
    set_status(corder, "delivery_refused")
    with pytest.raises(PaymentRefused):
        refund(row, owner, "cancel")
    refund(row, owner, "refused", "5")
    set_status(corder, "cancelled")
    with pytest.raises(PaymentRefused):
        refund(row, owner, "refused")
    refund(row, owner, "late", "5")


def test_the_amount_may_not_exceed_what_is_left_of_the_row(corder, staff, owner):
    row = paid_row(corder, staff, "30")
    set_status(corder, "cancelled")
    with pytest.raises(PaymentRefused):
        refund(row, owner, "late", "30.01")
    refund(row, owner, "late", "30")


def test_correction_is_limited_to_the_overpaid_part(corder, staff, owner):
    row = paid_row(corder, staff)
    Payment.objects.create(order=corder, kind="payment", method="cash", amount=D("10"))
    with pytest.raises(PaymentRefused):
        refund(row, owner, "correction", "10.01")
    refund(row, owner, "correction", "10")  # live Confirmed order, overpaid part only
    with pytest.raises(PaymentRefused):  # nothing overpaid any more
        refund(row, owner, "correction", "0.01")


def test_an_unknown_code_is_a_validation_error(corder, staff, owner):
    row = paid_row(corder, staff)
    with pytest.raises(ValidationFailed):
        refund(row, owner, "dashboard")


def test_manual_refund_and_reversal_are_refused_while_a_payment_is_in_flight(
    corder, staff, owner, in_flight
):
    row = paid_row(corder, staff)
    lifecycle.start_cancel(corder, actor=owner, reason="x")
    in_flight["busy"] = True
    with pytest.raises(PaymentInFlight):
        refund(row, owner, "cancel", "5")
    with pytest.raises(PaymentInFlight):
        ledger.reverse_staff_payment(
            row.pk, amount=D("5"), reason="typo", actor=owner, **panel(row.pk)
        )
    assert not Payment.objects.filter(kind__in=["refund", "reversal"]).exists()
    in_flight["busy"] = False
    refund(row, owner, "cancel", "5")


@pytest.mark.parametrize("status", ["confirmed", "shipped", "cancelled", "delivered"])
def test_a_reversal_is_allowed_in_any_status(corder, staff, owner, status):
    row = paid_row(corder, staff, "20")
    set_status(corder, status)
    ledger.reverse_staff_payment(row.pk, amount=D("5"), reason="typo", actor=owner, **panel(row.pk))
    assert Payment.objects.filter(kind="reversal").count() == 1


def test_a_manual_late_refund_on_a_delivered_order_is_refused(corder, staff, owner):
    row = paid_row(corder, staff)
    set_status(corder, "delivered")
    with pytest.raises(PaymentRefused):
        refund(row, owner, "late", "5")
    assert not Payment.objects.filter(kind="refund").exists()
