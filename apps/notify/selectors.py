from datetime import datetime

from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Role

from .models import TelegramLink


def active_chat_id(user_id: int) -> int | None:
    link = TelegramLink.objects.filter(user_id=user_id, active=True, chat_id__isnull=False).first()
    return link.chat_id if link else None


def get_link(user_id: int) -> TelegramLink | None:
    return TelegramLink.objects.filter(user_id=user_id).first()


def owner_chat_ids() -> list[str]:
    """Chats of active owners that linked Telegram (used by the watchdog hook)."""
    rows = TelegramLink.objects.filter(
        Q(user__role=Role.OWNER),
        user__is_active=True,
        active=True,
        chat_id__isnull=False,
    ).values_list("chat_id", flat=True)
    return [str(chat_id) for chat_id in rows]


def pending_count() -> int:
    from .models import NotificationOutbox, Status

    return NotificationOutbox.objects.filter(
        status=Status.PENDING, next_try_at__lte=timezone.now()
    ).count()


def recent_count(template: str, to_address: str, since: datetime) -> int:
    """Rows of `template` queued to `to_address` since `since` (any status): a send cap."""
    from .models import NotificationOutbox

    return NotificationOutbox.objects.filter(
        template=template, to_address=to_address, created_at__gte=since
    ).count()
