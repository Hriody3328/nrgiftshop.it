"""The error pages: the portal has its own, which never lead to the shop (plan-028)."""

from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string
from django.views import defaults
from django.views.csrf import csrf_failure

from apps.core.hosts import in_portal


def _page(request: HttpRequest, name: str, status: int) -> HttpResponse:
    return HttpResponse(render_to_string(name, request=request), status=status)


def not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    if in_portal(request):
        return _page(request, "portal/404.html", 404)
    return defaults.page_not_found(request, exception or Exception())


def forbidden(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    name = "portal/403.html" if in_portal(request) or _staff(request) else "403.html"
    return _page(request, name, 403)


def _staff(request: HttpRequest) -> bool:
    return getattr(getattr(request, "user", None), "role", None) in ("owner", "staff")


def _plain(title: str, text: str, status: int) -> HttpResponse:
    return HttpResponse(
        render_to_string("portal/error_plain.html", {"title": title, "text": text}), status=status
    )


def server_error(request: HttpRequest) -> HttpResponse:
    if in_portal(request):
        text = "We have been notified. Please try again in a few minutes."
        return _plain("Something went wrong", text, 500)
    return defaults.server_error(request)


def form_too_old(request: HttpRequest, reason: str = "") -> HttpResponse:
    """`CSRF_FAILURE_VIEW`: an old tab posted after a login or logout in another one."""
    if in_portal(request):
        text = "Nothing was saved. Go back, reload the page and try again."
        return _plain("This page is too old", text, 403)
    return csrf_failure(request, reason=reason)
