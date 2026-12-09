from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from django.utils import translation

PORTAL_PREFIXES = ("/portal/", "/accounts/")


class PortalLanguageMiddleware:
    """Portal and auth pages follow `User.language` (they are outside i18n_patterns)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        user = request.user
        if request.path.startswith(PORTAL_PREFIXES) and user.is_authenticated:
            language = getattr(user, "language", None)
            if language:
                translation.activate(language)
                request.LANGUAGE_CODE = language
        return self.get_response(request)
