"""Keeps the portal and the shop apart, as if they were two projects (plan-028, D0016)."""

import logging
from collections.abc import Callable

from django.conf import settings
from django.contrib.auth import logout
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound, HttpResponseRedirect
from django.utils import translation

from apps.core import host_paths
from apps.core.hosts import Face, face
from apps.core.views.errors import not_found

from .adapters import reverse_in
from .host_rules import kind_allowed
from .language import STAFF_LANGUAGE

logger = logging.getLogger(__name__)
NO_ROUTES = "config.urls_none"


class HostGuardMiddleware:
    """Single mode: does nothing. Otherwise, by the request's host: refuse the addresses of the
    other site (its own 404 page, which never names the other site) and end a session whose
    account does not belong here. It answers by itself instead of raising, and then hides the
    URL table, so the outer locale / slash middleware cannot turn the 404 into a redirect."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        here = face(request)
        if here is Face.SINGLE or request.path_info in host_paths.HEALTH:
            return self.get_response(request)
        if here is Face.NONE:
            return self._closed(request, HttpResponseNotFound(content_type="text/plain"))
        user = request.user
        if user.is_authenticated and not kind_allowed(user, here):
            logger.warning("session ended: user#%s does not belong on the %s site", user.pk, here)
            logout(request)
        target = host_paths.moved(here, request.method or "", request.path_info)
        if target:
            return self._closed(request, self._redirect(request, target))
        if not host_paths.served(here, request.path_info) or (
            request.path_info == host_paths.STAFF_LOGIN and here is Face.SHOP
        ):
            return self._closed(request, self._not_found(request, here))
        return self.get_response(request)

    @staticmethod
    def _closed(request: HttpRequest, response: HttpResponse) -> HttpResponse:
        request.urlconf = NO_ROUTES  # type: ignore[attr-defined]
        return response

    @staticmethod
    def _redirect(request: HttpRequest, target: str) -> HttpResponse:
        if target == "portal-home":
            url = host_paths.PORTAL_HOME
        else:
            url = reverse_in(request, "storefront:login")
            query = request.META.get("QUERY_STRING", "")
            url = f"{url}?{query}" if query else url
        response = HttpResponseRedirect(url)
        response["Cache-Control"] = "no-store"
        return response

    @staticmethod
    def _not_found(request: HttpRequest, here: Face) -> HttpResponse:
        if here is Face.PORTAL:
            language = STAFF_LANGUAGE
        else:
            language = translation.get_language() or settings.LANGUAGE_CODE  # as any shop 404
        request.LANGUAGE_CODE = language
        with translation.override(language):
            return not_found(request)
