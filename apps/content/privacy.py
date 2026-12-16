"""The content privacy section (plan-007 §2.17, rank 40): contact messages (matched by email:
the table has no user column)."""

from functools import reduce
from operator import or_
from typing import Any

from django.db.models import Q, QuerySet

from apps.accounts.privacy import Subject, iso
from apps.notify.models import NotificationOutbox

from .models import ContactMessage

RANK = 40


def _messages(s: Subject) -> QuerySet[ContactMessage]:
    if not s.emails:
        return ContactMessage.objects.none()
    return ContactMessage.objects.filter(reduce(or_, (Q(email__iexact=e) for e in s.emails)))


def _contact_outbox(ids: list[int]) -> QuerySet[NotificationOutbox]:
    """The queued / sent copies of these messages (dedupe keys `contact:<id>` for the shop
    address or the alert address, `contact:<id>:u<owner>` for each owner; see services/contact)."""
    if not ids:
        return NotificationOutbox.objects.none()
    cond = Q(dedupe_key__in=[f"contact:{i}" for i in ids])
    for i in ids:
        cond |= Q(dedupe_key__startswith=f"contact:{i}:u")
    return NotificationOutbox.objects.filter(template="contact_message").filter(cond)


class ContentSection:
    key = "content"
    rank = RANK

    def lock(self, s: Subject) -> None:
        """Nothing to lock."""

    def blockers(self, s: Subject) -> list[str]:
        return []

    def export(self, s: Subject) -> dict[str, Any]:
        return {
            "contact_messages": [
                {
                    "name": m.name,
                    "email": m.email,
                    "phone": m.phone,
                    "message": m.message,
                    "language": m.language,
                    "sent_at": iso(m.created_at),
                }
                for m in _messages(s).order_by("id")
            ]
        }

    def erase(self, s: Subject) -> dict[str, int]:
        # The shop-alert copies in the outbox hold the name, email, phone and text: collect the
        # ids first (the delete below removes the rows that identify them).
        ids = list(_messages(s).values_list("pk", flat=True))
        outbox = _contact_outbox(ids).delete()[0]
        return {"contact_messages": _messages(s).delete()[0], "contact_outbox_rows": outbox}
