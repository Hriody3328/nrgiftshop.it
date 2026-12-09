from django.conf import settings
from django.db import transaction

from apps.accounts.models import Language, User
from apps.audit.services import log_activity

from .models import PortalPreference
from .selectors import REGISTRY, get_preference

__all__ = [
    "InvalidLanguageError",
    "InvalidPreferenceError",
    "get_preference",
    "set_preference",
    "set_user_language",
]


class InvalidLanguageError(ValueError):
    """The requested language is not one of the site languages."""


class InvalidPreferenceError(ValueError):
    """Unknown preference key or a value the key does not allow."""


def set_preference(user: User, key: str, value: str) -> None:
    """Remember a UI setting for this user (validated against the registry)."""
    if value not in REGISTRY.get(key, frozenset()):
        raise InvalidPreferenceError(f"{key}={value}")
    PortalPreference.objects.update_or_create(user=user, key=key, defaults={"value": value})


@transaction.atomic
def set_user_language(user: User, language: str) -> None:
    """Store the portal language on the user (the portal follows `User.language`)."""
    if language not in {code for code, _ in settings.LANGUAGES}:
        raise InvalidLanguageError(language)
    if user.language == language:
        return
    user.language = Language(language)
    user.save(update_fields=["language"])
    log_activity("user.language_changed", obj=user, data={"language": language})
