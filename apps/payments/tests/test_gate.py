"""The verification gate (S2-S4, S16-S18): T03-T09, T29-T34 and the no-bypass edges."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.notify.models import NotificationOutbox
from apps.orders import hooks as order_hooks
from apps.orders.errors import PermissionDeniedError, TransitionRefused
from apps.orders.models import Order, OrderCredit, Payment
from apps.orders.selectors import balance
from apps.orders.services import lifecycle
from apps.orders.services.expiry import expire_due
from apps.orders.tests.svc import paypal_in
from apps.payments.models import AttemptStatus, PaymentAttempt, RefundAttempt, RefundStatus
from apps.payments.services import gate
from apps.payments.services.gate import Verdict
from apps.payments.tests.helpers import capture_json, new_a, new_b, start
from integrations.paypal.fake import (
    completed_capture,
    declined_capture,
    pending_capture,
    refund_json,
)
from integrations.paypal.protocol import parse_capture, parse_refund

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def in_flight(att: PaymentAttempt, status: str = AttemptStatus.CAPTURING) -> PaymentAttempt:
    PaymentAttempt.objects.filter(pk=att.pk).update(status=status)
    att.refresh_from_db()
    return att


def cap(att: PaymentAttempt, **kw):
    return parse_capture(capture_json(att, **kw))


def alerts(text: str) -> int:
    return NotificationOutbox.objects.filter(context__message__icontains=text).count()


class Probe:
    """Records, at every `on_ledger_changed`, what the order and its attempt look like."""

    def __init__(self, att: PaymentAttempt | None = None) -> None:
        self.att = att
        self.seen: list[tuple[bool, str]] = []
        self.saved = order_hooks.registered_hooks()
        order_hooks.clear_hooks()
        order_hooks.register_on_ledger_changed(self.probe)

    def probe(self, order: Order) -> None:
        flagged = Order.objects.get(pk=order.pk).needs_review
        status = PaymentAttempt.objects.get(pk=self.att.pk).status if self.att else ""
        self.seen.append((flagged, status))

    def close(self) -> None:
        order_hooks.restore_hooks(self.saved)


@pytest.fixture
def probe_for():
    probes: list[Probe] = []

    def make(att=None):
        p = Probe(att)
        probes.append(p)
        return p

    yield make
    for p in probes:
        p.close()


# --- S3 ------------------------------------------------------------------------------------
def test_t03_other_merchant_no_row_alert_attempt_failed(stocked):
    att = in_flight(start(new_a(stocked)))
    out = gate.record_capture(cap(att, merchant_id="SOMEONE_ELSE"), attempt=att)
    assert out.verdict == Verdict.FOREIGN_MERCHANT
    assert not Payment.objects.exists()
    att.refresh_from_db()
    assert att.status == AttemptStatus.FAILED
    assert alerts("CAP1") >= 1


def test_t04_foreign_currency_no_row_order_flagged_expiry_skips(stocked):
    order = new_a(stocked)
    att = in_flight(start(order))
    out = gate.record_capture(cap(att, currency="USD"), attempt=att)
    assert out.verdict == Verdict.FOREIGN_CURRENCY and not Payment.objects.exists()
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "foreign_currency_capture"
    att.refresh_from_db()
    assert att.status == AttemptStatus.NEEDS_OWNER
    Order.objects.filter(pk=order.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    expire_due()
    order.refresh_from_db()
    assert order.status == "new"  # a flagged order is never expired under captured money
    assert alerts("CAP1") >= 1


def test_t05_orphan_no_attempt_no_row_alert_with_capture_id(stocked):
    out = gate.record_capture(parse_capture(completed_capture(id="CAPORPHAN", order_id="NOPE")))
    assert out.verdict == Verdict.ORPHAN and out.order_id is None
    assert not Payment.objects.exists()
    assert alerts("CAPORPHAN") == NotificationOutbox.objects.count() >= 1


def test_orphan_when_paypal_sends_no_order_id(stocked):
    att = in_flight(start(new_a(stocked)))
    out = gate.record_capture(cap(att, order_id=None), attempt=att)
    assert out.verdict == Verdict.ORPHAN  # the lookup is by PayPal order id only (S3)


def test_t06_custom_id_mismatch_with_matching_order_id_writes_and_flags(stocked):
    order = new_a(stocked)
    att = in_flight(start(order))
    out = gate.record_capture(cap(att, custom_id="someone-else"), attempt=att)
    assert out.verdict == Verdict.RECORDED and out.flagged.startswith("paypal_capture")
    assert "custom_id_differs" in out.flagged
    order.refresh_from_db()
    assert order.needs_review and order.status == "new"  # full money, but never auto-confirmed


def test_t07_three_decimals_refused():
    bad = replace(parse_capture(completed_capture(id="CAPDEC", order_id="O1")), amount=D("10.005"))
    out = gate.record_capture(bad)
    assert out.verdict == Verdict.INVALID and not Payment.objects.exists()


def test_t08_amount_differs_is_flagged_before_the_insert_and_never_confirms(stocked, probe_for):
    order = new_a(stocked)
    att = in_flight(start(order))
    probe = probe_for(att)
    out = gate.record_capture(cap(att, amount="100.00"), attempt=att)  # A captured above its total
    assert out.verdict == Verdict.RECORDED
    assert {"amount_differs", "overpaid"} <= set(out.flagged.split(": ")[1].split(", "))
    assert probe.seen and probe.seen[0] == (True, AttemptStatus.CAPTURED)  # flag + status first
    order.refresh_from_db()
    assert order.status == "new" and order.needs_review


def test_clean_capture_links_attempt_before_the_hook_and_confirms(stocked, probe_for):
    order = new_a(stocked)
    att = in_flight(start(order))
    probe = probe_for(att)
    out = gate.record_capture(cap(att), attempt=att)
    assert out.verdict == Verdict.RECORDED and out.flagged == ""
    assert probe.seen == [(False, AttemptStatus.CAPTURED)]
    att.refresh_from_db()
    assert att.payment_id == out.payment.pk and att.paypal_capture_id == "CAP1"
    assert att.finished_at is not None
    assert out.payment.paypal_fee == D("0.60") and out.payment.paypal_net == D("9.40")


def test_full_capture_auto_confirms_option_a(stocked):
    order = new_a(stocked)
    att = in_flight(start(order))
    out = gate.record_capture(cap(att), attempt=att)
    assert out.recorded
    order.refresh_from_db()
    assert order.status == "confirmed"


def test_t09_same_capture_twice_one_row(stocked):
    att = in_flight(start(new_a(stocked)))
    first = gate.record_capture(cap(att), attempt=att)
    second = gate.record_capture(cap(att), attempt=att)
    assert first.recorded and second.verdict == Verdict.DUPLICATE
    assert Payment.objects.filter(paypal_capture_id="CAP1").count() == 1


def test_duplicate_wins_even_when_paypal_now_says_refunded(stocked):
    att = in_flight(start(new_a(stocked)))
    gate.record_capture(cap(att), attempt=att)
    refunded = parse_capture(capture_json(att, "CAP1", amount="55.90"))
    refunded = replace(refunded, status="REFUNDED")
    assert gate.record_capture(refunded, attempt=att).verdict == Verdict.DUPLICATE


@pytest.mark.parametrize("closed", ["voided", "expired", "declined", "failed"])
def test_a18_capture_found_for_a_closed_attempt_is_written_and_flagged(stocked, closed):
    order = new_a(stocked)
    att = in_flight(start(order), closed)
    out = gate.record_capture(cap(att))
    assert out.recorded and f"attempt_{closed}" in out.flagged
    order.refresh_from_db()
    assert order.needs_review and order.status == "new"
    att.refresh_from_db()
    assert att.status == AttemptStatus.CAPTURED and att.payment_id == out.payment.pk


def test_balance_attempt_on_a_new_order_is_not_payable_but_never_lost(stocked):
    order = new_a(stocked)
    att = start(order)
    PaymentAttempt.objects.filter(pk=att.pk).update(purpose="balance", status="capturing")
    att.refresh_from_db()
    out = gate.record_capture(cap(att), attempt=att)
    assert out.recorded and "order_not_payable" in out.flagged


def test_pending_and_declined_captures_write_nothing(stocked):
    att = in_flight(start(new_a(stocked)))
    pending = gate.record_capture(parse_capture(pending_capture(
        id="CAPP", amount=f"{att.amount:.2f}", custom_id=str(att.public_id),
        order_id=att.paypal_order_id)), attempt=att)  # fmt: skip
    assert pending.verdict == Verdict.PENDING
    att.refresh_from_db()
    assert att.status == AttemptStatus.PENDING and att.paypal_capture_id == "CAPP"
    dec = parse_capture(
        declined_capture(id="CAPD", amount=f"{att.amount:.2f}", order_id=att.paypal_order_id)
    )
    declined = gate.record_capture(dec, attempt=att)
    assert declined.verdict == Verdict.DECLINED and not Payment.objects.exists()
    att.refresh_from_db()
    assert att.status == AttemptStatus.DECLINED


# --- refunds -------------------------------------------------------------------------------
def paid_a(stocked):
    order = new_a(stocked)
    paypal_in(order, str(order.total))
    order.refresh_from_db()
    return order, Payment.objects.get(order=order, kind="payment")


def refund_attempt(order, capture, amount="55.90", reason="cancel", **kw):
    return RefundAttempt.objects.create(
        order=order, capture=capture, amount=D(amount), reason=reason, **kw
    )


def refund_obj(capture, amount="55.90", rid="REF1", status="COMPLETED", **kw):
    return parse_refund(
        refund_json(
            id=rid, capture_id=capture.paypal_capture_id, amount=amount, status=status, **kw
        )
    )


def test_t30_last_cancel_refund_finishes_the_cancel_in_the_same_transaction(stocked, owner):
    order, capture = paid_a(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    att = refund_attempt(order, capture)
    out = gate.record_refund(att, refund_obj(capture))
    assert out.recorded
    order.refresh_from_db()
    assert order.status == "cancelled"
    att.refresh_from_db()
    assert att.status == RefundStatus.COMPLETED and att.payment_id == out.payment.pk
    assert att.credit is not None and att.paypal_refund_id == "REF1"


def test_t31_abort_cancel_refused_while_a_refund_is_pending(stocked, owner):
    order, capture = paid_a(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="customer asked")
    refund_attempt(order, capture)  # pending, in flight
    with pytest.raises(TransitionRefused):
        lifecycle.abort_cancel(order, actor=owner, reason="changed my mind")


def test_refund_pending_failed_and_repeat(stocked, owner):
    order, capture = paid_a(stocked)
    lifecycle.start_cancel(order, actor=owner, reason="x")
    att = refund_attempt(order, capture)
    assert gate.record_refund(att, refund_obj(capture, status="PENDING")).verdict == Verdict.PENDING
    att.refresh_from_db()
    assert att.status == RefundStatus.PENDING and att.paypal_refund_id == "REF1"
    failed = gate.record_refund(att, refund_obj(capture, status="FAILED"))
    assert failed.verdict == Verdict.FAILED
    att.refresh_from_db()
    assert att.status == RefundStatus.FAILED
    assert not Payment.objects.filter(kind="refund").exists()


def test_t32_refused_deposit_refund_credits_and_keeps_balance_zero(stocked, owner, staff):
    order = new_b(stocked)
    paypal_in(order, str(order.deposit_amount))
    lifecycle.confirm_b(order, actor=staff)
    lifecycle.ready(order, actor=staff)
    lifecycle.refuse_delivery(order, actor=owner, reason="not home", deposit="refund")
    order.refresh_from_db()
    assert order.status == "delivery_refused" and balance(order).balance == 0
    capture = Payment.objects.get(order=order, kind="payment")
    att = refund_attempt(order, capture, amount=str(order.deposit_amount), reason="refused")
    out = gate.record_refund(att, refund_obj(capture, amount=str(order.deposit_amount)))
    assert out.recorded and out.flagged == ""
    b = balance(order)
    assert b.balance == 0 and b.paid == 0  # refund + credit: the balance did not re-open


def test_cancel_refund_on_a_non_cancelling_order_is_written_and_flagged(stocked):
    order, capture = paid_a(stocked)  # Confirmed, not Cancelling
    att = refund_attempt(order, capture, amount="10.00", reason="cancel")
    out = gate.record_refund(att, refund_obj(capture, amount="10.00"))
    assert out.recorded and "cancel_refund_not_cancelling" in out.flagged
    assert Order.objects.get(pk=order.pk).needs_review


def test_t34_refund_above_the_capture_is_written_and_flagged(stocked):
    order, capture = paid_a(stocked)
    att = refund_attempt(order, capture, amount="60.00", reason="correction")
    out = gate.record_refund(att, refund_obj(capture, amount="60.00"))
    assert out.recorded and "above_capture" in out.flagged


def test_refund_for_another_capture_goes_to_unknown_and_the_owner(stocked):
    order, capture = paid_a(stocked)
    att = refund_attempt(order, capture, amount="10.00")
    wrong = parse_refund(refund_json(id="REFW", capture_id="OTHERCAP", amount="10.00"))
    out = gate.record_refund(att, wrong)
    assert out.verdict == Verdict.MISMATCH
    att.refresh_from_db()
    assert att.status == RefundStatus.UNKNOWN
    assert not Payment.objects.filter(kind="refund").exists()


def test_t29_dashboard_refund_no_credit_flagged_then_owner_classifies(stocked, owner, staff):
    order, capture = paid_a(stocked)
    out = gate.record_dashboard_refund(capture, refund_obj(capture, amount="20.00", rid="REFD"))
    assert out.recorded and out.flagged == "dashboard_refund"
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "dashboard_refund"
    assert not OrderCredit.objects.filter(order=order).exists()
    att = RefundAttempt.objects.get(paypal_refund_id="REFD")
    assert att.reason == "dashboard" and att.status == RefundStatus.COMPLETED
    # same refund twice -> no second row
    again = gate.record_dashboard_refund(capture, refund_obj(capture, amount="20.00", rid="REFD"))
    assert again.verdict == Verdict.DUPLICATE
    with pytest.raises(PermissionDeniedError):
        gate.classify_dashboard_refund(out.payment, reason="ok", actor=staff)
    done = gate.classify_dashboard_refund(out.payment, reason="it was a return", actor=owner)
    assert done.recorded
    att.refresh_from_db()
    assert att.credit is not None and att.credit.amount == D("20.00")
    order.refresh_from_db()
    assert order.needs_review  # classifying NEVER clears the flag: the owner uses clear_review
    with pytest.raises(Exception):  # noqa: B017  classified once
        gate.classify_dashboard_refund(out.payment, reason="again", actor=owner)


def test_classify_leaves_a_flag_with_another_reason(stocked, owner):
    from apps.orders.services.review import flag_review

    order, capture = paid_a(stocked)
    flag_review(order, "something_else")
    out = gate.record_dashboard_refund(capture, refund_obj(capture, amount="5.00", rid="REFE"))
    gate.classify_dashboard_refund(out.payment, reason="ok", actor=owner)
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "something_else"


def test_classify_never_clears_the_flag_the_owner_clears_it_explicitly(stocked, owner):
    from apps.orders.services.review import clear_review

    order, capture = paid_a(stocked)
    r1 = gate.record_dashboard_refund(capture, refund_obj(capture, amount="5.00", rid="R1"))
    r2 = gate.record_dashboard_refund(capture, refund_obj(capture, amount="6.00", rid="R2"))
    gate.classify_dashboard_refund(r1.payment, reason="ok", actor=owner)
    gate.classify_dashboard_refund(r2.payment, reason="ok", actor=owner)
    assert Order.objects.get(pk=order.pk).needs_review  # even after the last one
    clear_review(order, actor=owner, reason="checked")
    assert not Order.objects.get(pk=order.pk).needs_review


# --- reversals -----------------------------------------------------------------------------
def test_t33_reversal_flags_first_blocks_delivery_and_is_written_once(stocked, owner, probe_for):
    order, capture = paid_a(stocked)
    probe = probe_for()
    out = gate.record_reversal(capture, resource_id="REV1", amount=D("55.90"))
    assert out.recorded and out.flagged.startswith("paypal: reversal")
    assert probe.seen and probe.seen[0][0] is True  # flagged before the hooks ran
    order.refresh_from_db()
    assert order.needs_review
    assert balance(order).balance == D("55.90")
    again = gate.record_reversal(capture, resource_id="REV1", amount=D("55.90"))
    assert again.verdict == Verdict.DUPLICATE
    assert Payment.objects.filter(kind="reversal").count() == 1


def test_t34_reversal_above_the_capture_is_written_and_flagged(stocked):
    _order, capture = paid_a(stocked)
    gate.record_reversal(capture, resource_id="REVA", amount=D("50.00"))
    out = gate.record_reversal(capture, resource_id="REVB", amount=D("50.00"))
    # the order was flagged by REVA already: this call set no flag, but still raised the risk
    assert out.recorded and out.flagged == "" and "above_capture" in out.risk
    assert Payment.objects.filter(kind="reversal").count() == 2
