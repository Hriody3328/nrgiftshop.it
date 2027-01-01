from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.utils import translation

from apps.core.hosts import Face, face

from . import reauth
from .adapters import LANGUAGE_SESSION_KEY, reverse_in, valid_language
from .language import STAFF_LANGUAGE, language_of
from .models import Role

PORTAL_PREFIXES = ("/portal/", "/accounts/")
STAFF_LOGIN_PATH = "/accounts/login/"


def _is_customer(request: HttpRequest) -> bool:
    user = request.user
    return bool(user.is_authenticated and getattr(user, "role", None) == Role.CUSTOMER)


class PortalLanguageMiddleware:
    """Portal and auth pages are outside i18n_patterns. The portal is English only: owner and
    staff always get English, customers on /accounts/ follow `User.language`. Anonymous visitors
    on /accounts/ follow the shop language they were browsing (`session["nr_lang"]`, the reset
    and cancel pages of customers); without it the staff login page is English and the other
    pages keep the browser language (a customer opening a mailed link in a new browser)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path.startswith(PORTAL_PREFIXES):
            user = request.user
            language: str | None
            if face(request) is Face.PORTAL:
                language = STAFF_LANGUAGE
            elif user.is_authenticated:
                language = language_of(user)
            elif request.path.startswith("/accounts/"):
                language = valid_language(request.session.get(LANGUAGE_SESSION_KEY))
                if language is None and request.path == STAFF_LOGIN_PATH:
                    language = STAFF_LANGUAGE
            else:
                language = STAFF_LANGUAGE
            if language:
                request.LANGUAGE_CODE = language
                # `override` puts the previous language back, so it cannot leak to the next request
                # (or, in tests, to the next test that runs on the same thread).
                with translation.override(language):
                    return self.get_response(request)
        return self.get_response(request)


class SessionPolicyMiddleware:
    """Customers stay signed in 7 days idle (F22). allauth sets the expiry after login (remember
    -> SESSION_COOKIE_AGE, else browser close), so a login signal cannot do this: fix it here on
    the next request. Staff keep SESSION_COOKIE_AGE. A browser-close session is left alone."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        customer = _is_customer(request)
        if customer:
            session = request.session
            if (
                not session.get_expire_at_browser_close()
                and session.get_expiry_age() != settings.CUSTOMER_SESSION_AGE
            ):
                session.set_expiry(settings.CUSTOMER_SESSION_AGE)
        response = self.get_response(request)
        if customer and not response.has_header("Cache-Control"):
            response["Cache-Control"] = "private"  # the page differs per user
        return response


class CustomerAuthGuardMiddleware:
    """allauth URLs a customer may not use as they are (matched by url name, never by path):
    set password needs a fresh authentication, 2FA does not exist for customers, and the
    password re-entry page is useless without a password (R24)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., HttpResponse],
        view_args: tuple[Any, ...],
        view_kwargs: dict[str, Any],
    ) -> HttpResponse | None:
        match = request.resolver_match
        if match is None or not _is_customer(request):
            return None
        name = match.url_name or ""
        if name.startswith("mfa_"):
            raise Http404
        if name == "account_set_password" and not reauth.is_fresh(request):
            return self._confirm(request)
        user: Any = request.user
        if name == "account_reauthenticate" and not user.has_usable_password():
            return self._confirm(request)
        return None

    @staticmethod
    def _confirm(request: HttpRequest) -> HttpResponse:
        url = reverse_in(request, "storefront:account_confirm")
        return HttpResponseRedirect(f"{url}?{urlencode({'next': request.get_full_path()})}")
