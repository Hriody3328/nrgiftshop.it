"""The daily sweep (A1): T50. It flags what PayPal shows beyond the ledger, writes no money."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.tests.svc import paypal_row
from apps.payments.models import PaymentAttempt, RefundAttempt
from apps.payments.services import sweep
from apps.payments.tests.wp4_helpers import alerts, paid_a_order
from integrations.paypal import Timeout
from integrations.paypal.fake import FakePayPalClient, capture_json

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def paypal_says(att, capture_id="CAP1", status="REFUNDED", refunded: str | None = None):
    data = capture_json(
        id=capture_id,
        status=status,
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        order_id=att.paypal_order_id,
    )
    if refunded is not None:
        data["seller_receivable_breakdown"]["total_refunded_amount"] = {
            "currency_code": "EUR",
            "value": refunded,
        }
    FakePayPalClient.script("get_capture", data)


def test_t50_a_refund_in_paypal_that_the_ledger_lacks_is_flagged_and_alerted_without_money(
    stocked,
):
    order, _capture, att = paid_a_order(stocked)
    rows = Payment.objects.count()
    paypal_says(att, status="REFUNDED")
    stats = sweep.run_sweep()
    assert stats == {"checked": 1, "mismatches": 1, "errors": 0}
    order.refresh_from_db()
    assert order.needs_review and order.review_reason == "paypal_mismatch"
    assert alerts("does not hold that refund") >= 1
    assert Payment.objects.count() == rows  # the sweep never writes money
    att.refresh_from_db()
    assert att.last_checked_at is not None and att.last_paypal_status == "REFUNDED"


def test_a_refund_the_ledger_already_has_is_not_a_mismatch(stocked):
    order, _capture, att = paid_a_order(stocked)
    paypal_row(order, "refund", "55.90")
    paypal_says(att, status="REFUNDED")
    assert sweep.run_sweep()["mismatches"] == 0
    assert not Order.objects.get(pk=order.pk).needs_review


def test_a_pending_portal_refund_covers_what_paypal_already_shows(stocked):
    order, capture, att = paid_a_order(stocked)
    RefundAttempt.objects.create(order=order, capture=capture, amount=D("55.90"), reason="late")
    paypal_says(att, status="REFUNDED")
    assert sweep.run_sweep()["mismatches"] == 0


def test_partially_refunded_uses_paypals_total_when_it_is_given(stocked):
    order, _capture, att = paid_a_order(stocked)
    paypal_row(order, "refund", "10.00")
    paypal_says(att, status="PARTIALLY_REFUNDED", refunded="20.00")
    assert sweep.run_sweep()["mismatches"] == 1
    order.refresh_from_db()
    assert order.needs_review


def test_partially_refunded_that_the_ledger_matches_is_fine(stocked):
    order, _capture, att = paid_a_order(stocked)
    paypal_row(order, "refund", "20.00")
    paypal_says(att, status="PARTIALLY_REFUNDED", refunded="20.00")
    assert sweep.run_sweep()["mismatches"] == 0


def test_partially_refunded_without_a_total_needs_at_least_one_ledger_refund(stocked):
    _order, _capture, att = paid_a_order(stocked)
    paypal_says(att, status="PARTIALLY_REFUNDED")
    assert sweep.run_sweep()["mismatches"] == 1


def test_reversed_in_paypal_without_a_reversal_row_is_flagged(stocked):
    order, _capture, att = paid_a_order(stocked)
    paypal_says(att, status="REVERSED")
    assert sweep.run_sweep()["mismatches"] == 1
    assert Order.objects.get(pk=order.pk).needs_review


def test_reversed_in_paypal_with_the_reversal_row_is_fine(stocked):
    order, _capture, att = paid_a_order(stocked)
    paypal_row(order, "reversal", "55.90")
    paypal_says(att, status="REVERSED")
    assert sweep.run_sweep()["mismatches"] == 0
    assert not Order.objects.get(pk=order.pk).needs_review


def test_a_completed_capture_is_never_a_mismatch(stocked):
    _order, _capture, att = paid_a_order(stocked)
    paypal_says(att, status="COMPLETED")
    assert sweep.run_sweep()["mismatches"] == 0


# --- which captures are swept, the cursor, the budget ------------------------------------------
def test_final_orders_are_skipped_and_delivered_ones_only_for_180_days(stocked):
    o_final, _, _a_final = paid_a_order(stocked, "CAPF", ip="ip-f")
    _o_new, _, a_new = paid_a_order(stocked, "CAPN", ip="ip-n")
    o_old, _, _a_old = paid_a_order(stocked, "CAPO", ip="ip-o")
    o_lately, _, a_lately = paid_a_order(stocked, "CAPL", ip="ip-l")
    Order.objects.filter(pk=o_final.pk).update(status="cancelled")
    Order.objects.filter(pk__in=[o_old.pk, o_lately.pk]).update(status="delivered")
    now = timezone.now()
    for order, age in ((o_old, 200), (o_lately, 30)):
        OrderEvent.objects.create(
            order=order, type="delivered", to_status="delivered", at=now - timedelta(days=age)
        )
    FakePayPalClient.calls.clear()
    for capture_id, att in (("CAPN", a_new), ("CAPL", a_lately)):
        paypal_says(att, capture_id, status="COMPLETED")
    stats = sweep.run_sweep()
    assert stats["checked"] == 2
    asked = {c.kwargs["capture_id"] for c in FakePayPalClient.calls_to("get_capture")}
    assert asked == {"CAPN", "CAPL"}


def test_the_cursor_continues_where_the_last_run_stopped(stocked):
    _, _, a1 = paid_a_order(stocked, "CAP1", ip="ip-1")
    _, _, a2 = paid_a_order(stocked, "CAP2", ip="ip-2")
    FakePayPalClient.calls.clear()
    FakePayPalClient.script_always(
        "get_capture",
        lambda capture_id: capture_json(
            id=capture_id,
            status="COMPLETED",
            amount="55.90",
            order_id=PaymentAttempt.objects.get(paypal_capture_id=capture_id).paypal_order_id,
        ),
    )
    for _ in range(3):
        assert sweep.run_sweep(limit=1)["checked"] == 1
    asked = [c.kwargs["capture_id"] for c in FakePayPalClient.calls_to("get_capture")]
    assert asked[:2] != [asked[0], asked[0]] and asked[2] == asked[0]
    assert {a1.pk, a2.pk} == set(
        PaymentAttempt.objects.exclude(last_checked_at=None).values_list("pk", flat=True)
    )


def test_the_budget_stops_the_run(stocked):
    paid_a_order(stocked)
    FakePayPalClient.calls.clear()
    assert sweep.run_sweep(budget_seconds=0)["checked"] == 0
    assert not FakePayPalClient.calls_to("get_capture")


def test_a_paypal_error_on_one_capture_does_not_stop_the_sweep(stocked):
    paid_a_order(stocked, "CAP1", ip="ip-1")
    _, _, a2 = paid_a_order(stocked, "CAP2", ip="ip-2")
    FakePayPalClient.script("get_capture", Timeout("slow"))
    paypal_says(a2, "CAP2", status="COMPLETED")
    stats = sweep.run_sweep()
    assert stats["errors"] == 1 and stats["checked"] == 1
