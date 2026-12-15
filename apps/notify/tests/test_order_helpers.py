"""`recent_count` and `redact_sent` (used by the order mails, plan-005 B2)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.notify import selectors
from apps.notify.models import NotificationOutbox, Status
from apps.notify.services import notify, redact_sent

pytestmark = pytest.mark.django_db


def test_recent_count_filters_template_address_and_time():
    notify(template="t1", to_address="a@example.test", dedupe_key="k1")
    old = notify(template="t1", to_address="a@example.test", dedupe_key="k2")
    notify(template="t2", to_address="a@example.test", dedupe_key="k3")
    notify(template="t1", to_address="b@example.test", dedupe_key="k4")
    assert old is not None
    NotificationOutbox.objects.filter(pk=old.pk).update(
        created_at=timezone.now() - timedelta(days=2)
    )
    since = timezone.now() - timedelta(hours=24)
    assert selectors.recent_count("t1", "a@example.test", since) == 1


def test_redact_sent_final_rows_with_prefix_and_age():
    ctx = {"url": "u", "pin": "1", "keep": "x"}
    old = timezone.now() - timedelta(days=8)
    made = {}
    for name in ("sent", "failed", "pending", "fresh"):
        made[name] = notify(
            template="order_x", to_address="a@example.test", context=dict(ctx), dedupe_key=name
        )
        assert made[name] is not None
    for name, status in (("sent", Status.SENT), ("failed", Status.FAILED)):
        NotificationOutbox.objects.filter(pk=made[name].pk).update(status=status, created_at=old)
    NotificationOutbox.objects.filter(pk=made["pending"].pk).update(created_at=old)
    NotificationOutbox.objects.filter(pk=made["fresh"].pk).update(status=Status.FAILED)
    assert redact_sent(prefix="order_", keys=("url", "pin"), older_than=timedelta(days=7)) == 2
    for row in made.values():
        row.refresh_from_db()
    assert made["sent"].context == {"keep": "x"}
    assert made["failed"].context == {"keep": "x"}  # a failed row must not keep the link either
    assert made["pending"].context == ctx
    assert made["fresh"].context == ctx
    assert redact_sent(prefix="order_", keys=("url", "pin"), older_than=timedelta(days=7)) == 0
