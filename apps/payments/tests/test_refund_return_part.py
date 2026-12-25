"""plan-012 A1: `RefundAttempt.return_part` (payments 0003): set exactly for reason `return`, one
live attempt per part, and the migration refuses an old `return` attempt."""

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction

from apps.orders.tests.test_return_guards import in_state, sale
from apps.payments.models import RefundAttempt
from apps.payments.tests.test_models import make_refund

pytestmark = pytest.mark.django_db


def part_of(variant):
    s, ret = in_state(variant, "refunding")
    return s, ret.refund_parts.get()


def attempt(s, part, **kw) -> RefundAttempt:
    values = {"reason": "return", "return_part": part}
    values.update(kw)
    return make_refund(s.order, s.paypal, **values)


def refused(fn, match: str) -> None:
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        fn()


def test_return_part_goes_with_the_return_reason_only(variant):
    s, part = part_of(variant)
    refused(lambda: attempt(s, None), "pay_refund_return_part")
    refused(lambda: attempt(s, part, reason="cancel"), "pay_refund_return_part")
    attempt(s, part)
    make_refund(s.order, s.paypal)  # any other reason has no part
    assert list(part.refund_attempts.values_list("reason", flat=True)) == ["return"]


@pytest.mark.parametrize("live", ["pending", "unknown"])
def test_one_live_attempt_per_part(variant, live):
    s, part = part_of(variant)
    first = attempt(s, part, status=live)
    for status in ("pending", "unknown"):
        refused(lambda status=status: attempt(s, part, status=status), "one_live_per_part")
    attempt(s, part, status="failed")
    RefundAttempt.objects.filter(pk=first.pk).update(status="failed")
    attempt(s, part)


def test_completed_is_not_in_the_live_index(variant):
    """A released attempt can still complete after a second one did: both must be written."""
    s, part = part_of(variant)
    for row in (attempt(s, part, status="failed"), attempt(s, part)):
        RefundAttempt.objects.filter(pk=row.pk).update(
            status="completed", payment=_paypal_refund(s)
        )
    attempt(s, part)  # and a new pending one is not blocked by completed rows


def _paypal_refund(s):
    from apps.orders.tests.test_return_guards import refund_row

    return refund_row(s.paypal, "1.00")


@pytest.mark.django_db(transaction=True)
def test_0003_refuses_an_old_return_attempt(variant):
    with transaction.atomic():
        s = sale(variant)
    try:
        call_command("migrate", "payments", "0002", verbosity=0)
        with connection.cursor() as cur:
            cur.execute(
                "INSERT INTO payments_refundattempt (request_id, order_id, capture_id, amount,"
                " reason, status, error_text, created_at) VALUES (gen_random_uuid(), %s, %s, 1,"
                " 'return', 'failed', '', now())",
                [s.order.pk, s.paypal.pk],
            )
        with pytest.raises(RuntimeError, match="reason 'return'"):
            call_command("migrate", "payments", verbosity=0)
        with connection.cursor() as cur:
            cur.execute("DELETE FROM payments_refundattempt")
    finally:
        call_command("migrate", verbosity=0)
