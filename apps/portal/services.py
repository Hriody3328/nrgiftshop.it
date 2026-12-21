from apps.accounts.models import User

from .models import PortalPreference
from .selectors import REGISTRY, get_preference

__all__ = [
    "InvalidPreferenceError",
    "get_preference",
    "set_preference",
]


class InvalidPreferenceError(ValueError):
    """Unknown preference key or a value the key does not allow."""


def set_preference(user: User, key: str, value: str) -> None:
    """Remember a UI setting for this user (validated against the registry)."""
    if value not in REGISTRY.get(key, frozenset()):
        raise InvalidPreferenceError(f"{key}={value}")
    PortalPreference.objects.update_or_create(user=user, key=key, defaults={"value": value})
