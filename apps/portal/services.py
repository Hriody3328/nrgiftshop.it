from datetime import datetime

from django.utils import timezone

from apps.accounts.models import User

from .models import OnlineSeenMarker, PortalPreference
from .selectors import REGISTRY, get_preference

__all__ = [
    "InvalidPreferenceError",
    "ensure_online_seen_since",
    "get_preference",
    "mark_online_seen",
    "set_preference",
]


class InvalidPreferenceError(ValueError):
    """Unknown preference key or a value the key does not allow."""


def set_preference(user: User, key: str, value: str) -> None:
    """Remember a UI setting for this user (validated against the registry)."""
    if value not in REGISTRY.get(key, frozenset()):
        raise InvalidPreferenceError(f"{key}={value}")
    PortalPreference.objects.update_or_create(user=user, key=key, defaults={"value": value})


def mark_online_seen(user: User) -> None:
    """The user has opened the Online tab: the new-orders badge starts again from now."""
    OnlineSeenMarker.objects.update_or_create(
        user=user, defaults={"online_seen_at": timezone.now()}
    )


def ensure_online_seen_since(user: User) -> datetime:
    """The time the badge counts from. A user without a marker gets one set to now, so nobody
    starts with the whole backlog."""
    marker, _ = OnlineSeenMarker.objects.get_or_create(
        user=user, defaults={"online_seen_at": timezone.now()}
    )
    return marker.online_seen_at
