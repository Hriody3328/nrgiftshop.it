"""The notify privacy section (plan-007 §2.17, rank 50): queued / sent messages to the customer
and the Telegram link. (Staff-alert names are blanked by the orders section: it knows the
order numbers and notify must not import orders.)"""

from functools import reduce
from operator import or_
from typing import Any

from django.db.models import Q, QuerySet

from apps.accounts.privacy import Subject, iso

from .models import NotificationOutbox, TelegramLink

RANK = 50


def _outbox(s: Subject) -> QuerySet[NotificationOutbox]:
    cond = Q(to_user_id=s.user_id)
    addresses = set(s.emails)
    if s.account_email:  # also an account with no verified email (F6)
        addresses.add(s.account_email)
    if addresses:
        cond |= reduce(or_, (Q(to_address__iexact=e) for e in addresses))
    return NotificationOutbox.objects.filter(cond)


class NotifySection:
    key = "notify"
    rank = RANK

    def lock(self, s: Subject) -> None:
        """Nothing to lock."""

    def blockers(self, s: Subject) -> list[str]:
        return []

    def export(self, s: Subject) -> dict[str, Any]:
        return {
            "telegram_linked": TelegramLink.objects.filter(user_id=s.user_id, active=True).exists(),
            "messages": [
                {
                    "channel": m.channel,
                    "template": m.template,
                    "status": m.status,
                    "created_at": iso(m.created_at),
                    "sent_at": iso(m.sent_at),
                }
                for m in _outbox(s).order_by("id")
            ],
        }

    def erase(self, s: Subject) -> dict[str, int]:
        return {
            "outbox_rows": _outbox(s).delete()[0],
            "telegram_links": TelegramLink.objects.filter(user_id=s.user_id).delete()[0],
        }
