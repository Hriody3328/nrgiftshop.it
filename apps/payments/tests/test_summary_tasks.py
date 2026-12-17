"""Purge (T44), the staff money summary (T52) and the tick registration."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.core import tick_registry
from apps.notify.models import NotificationOutbox
from apps.orders.services import ledger
from apps.orders.tests.money_args import panel
from apps.payments import tasks
from apps.payments.models import PayPalWebhookEvent
from apps.payments.services import summary
from apps.payments.tests.helpers import balance_order

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready", "owner")]
D = Decimal


def event(event_id: str, days_old: int) -> PayPalWebhookEvent:
    return PayPalWebhookEvent.objects.create(
        event_id=event_id,
        event_type="PAYMENT.CAPTURE.COMPLETED",
        raw_body=b'{"id": "x"}',
        headers={"PAYPAL-TRANSMISSION-ID": "t"},
        status="ok",
        received_at=timezone.now() - timedelta(days=days_old),
    )


def test_t44_purge_blanks_bodies_and_headers_after_90_days_and_keeps_the_event():
    old, recent = event("OLD", 91), event("NEW", 89)
    assert summary.purge_webhook_bodies() == 1
    old.refresh_from_db()
    recent.refresh_from_db()
    assert old.raw_body is None and old.headers is None and old.event_id == "OLD"
    assert recent.raw_body is not None and recent.headers
    assert summary.purge_webhook_bodies() == 0


def test_purge_takes_a_clock_for_tests():
    event("E1", 10)
    assert summary.purge_webhook_bodies(now=timezone.now() + timedelta(days=100)) == 1


def outbox(text: str):
    return NotificationOutbox.objects.filter(context__title__icontains=text)


def test_t52_staff_summary_lists_each_user_with_count_and_sum(stocked, owner, staff):
    order = balance_order(owner, staff, stocked)
    ledger.record_staff_payment(order, method="cash", amount=D("5.00"), actor=staff)
    ledger.record_staff_payment(order, method="cash", amount=D("7.50"), actor=staff)
    row = ledger.record_staff_payment(
        order, method="card_terminal", amount=D("10.00"), reference="POS-1", actor=staff
    )
    ledger.reverse_staff_payment(
        row.pk, amount=D("10.00"), reason="mistake", **panel(row.pk), actor=owner
    )
    staff.full_name = "Giulia Bianchi"
    staff.save(update_fields=["full_name"])
    lines = summary.send_staff_money_summary(day=timezone.localdate())
    assert lines == 3
    [sent] = outbox("Staff money")
    message = sent.context["message"]
    assert "Giulia Bianchi: payment cash 2 x, total 12.50 EUR" in message
    assert "payment card 1 x, total 10.00 EUR" in message
    assert "user#" in message  # the owner's own reversal
    assert "reversal card 1 x, total 10.00 EUR" in message


def test_t52_nothing_is_sent_when_nobody_recorded_money(owner):
    assert summary.send_staff_money_summary(day=timezone.localdate()) == 0
    assert not outbox("Staff money").exists()
    assert summary.send_staff_money_summary() == 0  # yesterday


def test_staff_summary_is_sent_once_per_day(stocked, owner, staff):
    order = balance_order(owner, staff, stocked)
    ledger.record_staff_payment(order, method="cash", amount=D("5.00"), actor=staff)
    today = timezone.localdate()
    summary.send_staff_money_summary(day=today)
    summary.send_staff_money_summary(day=today)
    assert outbox("Staff money").count() == 1
    assert summary.send_staff_money_summary(day=today - timedelta(days=1)) == 0  # other day


def test_a_missed_day_is_sent_by_the_next_run(stocked, owner, staff):
    order = balance_order(owner, staff, stocked)
    ledger.record_staff_payment(order, method="cash", amount=D("5.00"), actor=staff)
    t = timezone.localdate()
    # Runs at 23:59 on t - 1 and at 00:00 on t + 1 (so the run of t never happened, the old
    # "yesterday only" summary would have skipped t): the later run still covers t.
    assert summary.send_staff_money_summary(today=t) == 0
    assert summary.send_staff_money_summary(today=t + timedelta(days=2)) == 1
    assert outbox("Staff money").count() == 1
    summary.send_staff_money_summary(today=t + timedelta(days=3))  # re-covered: no duplicate
    assert outbox("Staff money").count() == 1
    # Older than the 7-day window is not backfilled.
    assert summary.send_staff_money_summary(today=t + timedelta(days=30)) == 0


def test_the_summary_ignores_paypal_rows_and_other_days(stocked, owner, staff):
    from apps.payments.tests.wp4_helpers import paid_a_order

    paid_a_order(stocked)
    assert summary.send_staff_money_summary(day=timezone.localdate()) == 0


def test_ticks_are_registered_with_a_dead_man_age():
    expected = {
        "payments_webhooks": (timedelta(minutes=1), timedelta(minutes=30)),
        "payments_reconcile": (timedelta(minutes=5), timedelta(minutes=30)),
        "payments_sweep": (timedelta(days=1), timedelta(days=2)),
        "payments_purge": (timedelta(days=1), timedelta(days=2)),
        "payments_staff_summary": (timedelta(days=1), timedelta(days=2)),
    }
    for name, (every, max_age) in expected.items():
        task = tick_registry.get_task(name)
        assert task is not None, name
        assert task.every == every and task.max_age == max_age and task.max_age > task.every


def test_the_tick_functions_run_on_an_empty_database(owner):
    assert tasks.payments_webhooks() == "0 events"
    assert tasks.payments_reconcile() == ""
    assert "checked=0" in tasks.payments_sweep()
    assert tasks.payments_purge() == "blanked 0"
    assert tasks.payments_staff_summary() == "0 lines"
