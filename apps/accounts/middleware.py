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
                request.LANGUAGE_CODE = language
                # `override` puts the previous language back, so it cannot leak to the next request
                # (or, in tests, to the next test that runs on the same thread).
                with translation.override(language):
                    return self.get_response(request)
        return self.get_response(request)
