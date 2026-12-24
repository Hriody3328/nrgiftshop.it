"""Request plumbing: boosted navigation (D0011: a boosted click is a page load, never a fragment
request) and the session middleware that lets a background poll leave the idle timeout alone."""

import re
from collections.abc import Callable
from functools import wraps
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpRequest, HttpResponse
from django.utils.cache import has_vary_header, patch_vary_headers

BOOSTED_HEADER = "HX-Boosted"
REQUEST_HEADER = "HX-Request"
PUSH_URL_HEADER = "HX-Push-Url"
# A redirect's #anchor never reaches the browser's XHR; nav.js reads it from this short cookie.
ANCHOR_COOKIE = "nav-anchor"
ANCHOR_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,40}")
ANCHOR_MAX_AGE = 10  # seconds: only the very next page reads it


class HtmxBoostMiddleware:
    """htmx `hx-boost` turns menu links and forms into AJAX requests that swap the whole `<body>`.
    Such a request also carries `HX-Request: true`, which some views read as "send only the rows".

    For a boosted request this middleware:
    - removes `HX-Request`, so every view (now and later) renders the full page exactly as for a
      normal browser load, and marks `request.htmx_boosted`;
    - answers a boosted POST that is not redirected with `HX-Push-Url: false`, so the address bar
      keeps the page the form was on (a POST-only URL in the history would fail on Back or reload);
    - passes the `#anchor` of a redirect (`/orders/X/#pay`) in a short cookie, because the
      browser drops it from the XHR that follows the redirect.

    A response that varies on `HX-Request` also varies on `HX-Boosted`, so no cache can hand a
    full page to a fragment request or the other way round.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        boosted = request.headers.get(BOOSTED_HEADER) == "true"
        request.htmx_boosted = boosted  # type: ignore[attr-defined]
        if boosted:
            request.META.pop("HTTP_HX_REQUEST", None)
            # request.headers is cached on first access; drop it so views see the change.
            request.__dict__.pop("headers", None)
        response = self.get_response(request)
        if boosted:
            self._boosted_response(request, response)
        if has_vary_header(response, REQUEST_HEADER):
            patch_vary_headers(response, (BOOSTED_HEADER,))
        return response

    @staticmethod
    def _boosted_response(request: HttpRequest, response: HttpResponse) -> None:
        redirect = 300 <= response.status_code < 400
        if not redirect:
            if request.method not in ("GET", "HEAD") and PUSH_URL_HEADER not in response:
                response[PUSH_URL_HEADER] = "false"
            return
        anchor = urlsplit(response.get("Location", "")).fragment
        if anchor and ANCHOR_RE.fullmatch(anchor):
            response.set_cookie(
                ANCHOR_COOKIE,
                anchor,
                max_age=ANCHOR_MAX_AGE,
                samesite="Lax",
                secure=request.is_secure(),
                httponly=False,  # read once by nav.js, then deleted; holds a page anchor only
            )


def keep_session_expiry(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """For a view the page calls by itself (a poll): the request must not count as activity, or
    an open tab would keep its user signed in for ever. See `IdleAwareSessionMiddleware`."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        request.keep_session_expiry = True  # type: ignore[attr-defined]
        return view(request, *args, **kwargs)

    return wrapper


class IdleAwareSessionMiddleware(SessionMiddleware):
    """Django's session middleware, except that a request marked by `keep_session_expiry` neither
    saves the session nor sends its cookie again (`SESSION_SAVE_EVERY_REQUEST` would move the
    expiry). A session whose key changed (flushed, expired, cycled) or whose data changed is
    handled as usual, so nothing written to it is lost."""

    def process_response(self, request: HttpRequest, response: HttpResponse) -> HttpResponse:
        if (
            getattr(request, "keep_session_expiry", False)
            and not request.session.modified
            and request.session.session_key == request.COOKIES.get(settings.SESSION_COOKIE_NAME)
        ):
            if request.session.accessed:
                patch_vary_headers(response, ("Cookie",))
            return response
        return super().process_response(request, response)
