from django.conf import settings
from django.db import transaction

from apps.accounts.models import Language, User
from apps.audit.services import log_activity


class InvalidLanguageError(ValueError):
    """The requested language is not one of the site languages."""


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
