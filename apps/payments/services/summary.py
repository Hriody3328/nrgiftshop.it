"""Housekeeping and the staff money summary (plan-006 S19, S20, R4).

`purge_webhook_bodies` blanks stored webhook bodies and headers after 90 days (S20).
`send_staff_money_summary` tells the owners, once a day, what each staff member recorded as cash,
card or bank money (the check on a member of staff who records fake cash and delivers, R4).
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.orders.models import Payment, PaymentKind, PaymentMethod
from apps.orders.services._common import alert_owners

from ..models import PayPalWebhookEvent

PURGE_AFTER = timedelta(days=90)
BACKFILL_DAYS = 7
STAFF_METHODS = (PaymentMethod.CASH, PaymentMethod.CARD_TERMINAL, PaymentMethod.BANK_TRANSFER)
METHOD_LABEL: dict[str, str] = {
    PaymentMethod.CASH: "cash",
    PaymentMethod.CARD_TERMINAL: "card",
    PaymentMethod.BANK_TRANSFER: "bank",
}


def purge_webhook_bodies(now: datetime | None = None) -> int:
    """Blank `raw_body` and `headers` of events received more than 90 days ago. The event row
    itself stays (it is the dedupe record). Returns how many rows were blanked."""
    cutoff = (now or timezone.now()) - PURGE_AFTER
    return (
        PayPalWebhookEvent.objects.filter(received_at__lt=cutoff)
        .filter(Q(raw_body__isnull=False) | Q(headers__isnull=False))
        .update(raw_body=None, headers=None)
    )


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = timezone.make_aware(datetime.combine(day, time.min))
    end = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))
    return start, end


def send_staff_money_summary(day: date | None = None, today: date | None = None) -> int:
    """The staff money summary of `day`; without `day`, of every day of the last 7 up to
    yesterday (local time), so a late or missed run never skips a day. Each day is one owner
    notification deduped by the day, so re-covering a day sends nothing twice. Returns the number
    of lines."""
    if day is not None:
        return _send_day(day)
    today = today or timezone.localdate()
    return sum(_send_day(today - timedelta(days=back)) for back in range(BACKFILL_DAYS, 0, -1))


def _send_day(day: date) -> int:
    """One owner notification with, per user, the count and sum of the payments (cash, card,
    bank) they recorded on `day` and the reversals they made. Nothing is sent when there were
    none."""
    start, end = _day_bounds(day)
    rows = list(
        Payment.objects.filter(
            created_at__gte=start,
            created_at__lt=end,
            recorded_by__isnull=False,
            method__in=STAFF_METHODS,
            kind__in=[PaymentKind.PAYMENT, PaymentKind.REVERSAL],
        )
        .values("recorded_by", "kind", "method")
        .annotate(n=Count("id"), total=Sum("amount"))
        .order_by("recorded_by", "kind", "method")
    )
    if not rows:
        return 0
    names = {
        u.pk: u.full_name or f"user#{u.pk}"
        for u in User.objects.filter(pk__in={r["recorded_by"] for r in rows})
    }
    lines = [
        f"{names[r['recorded_by']]}: "
        f"{'reversal' if r['kind'] == PaymentKind.REVERSAL else 'payment'} "
        f"{METHOD_LABEL[r['method']]} {r['n']} x, total {Decimal(r['total']):.2f} EUR"
        for r in rows
    ]
    with transaction.atomic():
        alert_owners(
            f"staff-money-{day.isoformat()}",
            f"Staff money recorded on {day.isoformat()}",
            "\n".join(lines),
        )
    return len(lines)
