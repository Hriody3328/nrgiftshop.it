"""`?coupon=CODE` link capture (plan-011 K23, R2, D17).

Allow-list: only GET / HEAD on a language-prefixed storefront path (`/it/...`, `/en/...`). The
code is stored in the session when it passes the K1 format and the rate limits; either way the
reply is a 302 to the same path without `coupon`, with `Cache-Control: no-store`, so the code
stays out of Referer, analytics and caches. No database lookup happens here.
"""

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, QueryDict
from django.utils.cache import add_never_cache_headers
from django.utils.encoding import escape_uri_path
from django.utils.http import escape_leading_slashes

from . import session
from .identity import normalize_code

PARAM = "coupon"


def _is_top_level_navigation(request: HttpRequest) -> bool:
    """A browser marks subresource loads (`<img src>`, fetch, iframe...) with `Sec-Fetch-*`; only a
    top-level navigation may store or count a code, so a third-party page cannot burn the
    visitor's rate-limit bucket. Requests without these headers behave as before."""
    mode = request.META.get("HTTP_SEC_FETCH_MODE")
    dest = request.META.get("HTTP_SEC_FETCH_DEST")
    return (mode is None or mode == "navigate") and (dest is None or dest == "document")


def _is_storefront_path(path: str) -> bool:
    return any(path.startswith(f"/{code}/") for code, _name in settings.LANGUAGES)


class CouponLinkMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if (
            request.method in ("GET", "HEAD")
            and PARAM in request.GET
            and _is_storefront_path(request.path)
            and _is_top_level_navigation(request)
        ):
            return self._capture(request)
        return self.get_response(request)

    @staticmethod
    def _capture(request: HttpRequest) -> HttpResponse:
        codes = request.GET.getlist(PARAM)
        code = normalize_code(codes[-1]) if codes else None
        if code is not None and session.check_rate(request).allowed:
            session.set_code(request, code)
        rest = QueryDict(mutable=True)
        for key, values in request.GET.lists():
            if key != PARAM:
                rest.setlist(key, values)
        location = escape_leading_slashes(escape_uri_path(request.path))  # %3F stays %3F
        if rest:
            location += "?" + rest.urlencode()
        response = HttpResponseRedirect(location)
        add_never_cache_headers(response)
        return response
