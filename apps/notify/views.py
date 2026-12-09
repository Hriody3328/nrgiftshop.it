from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.models import User
from apps.accounts.permissions import require_role

from . import selectors, services


def _status_context(request: HttpRequest) -> dict[str, object]:
    link = selectors.get_link(request.user.pk)
    return {"linked": bool(link and link.active), "deep_link": None}


@require_role("owner", "staff")
@require_GET
def status(request: HttpRequest) -> HttpResponse:
    """Portal menu page: current Telegram link status (the code is requested by POST to link/)."""
    return render(request, "portal/telegram_link.html", _status_context(request))


@require_role("owner", "staff")
@require_http_methods(["GET", "POST"])
def link(request: HttpRequest) -> HttpResponse:
    """GET: link status. POST: new one-time code -> page with the deep link."""
    context = _status_context(request)
    if request.method == "POST":
        user = request.user
        assert isinstance(user, User)  # noqa: S101
        code = services.create_link_code(user)
        context["deep_link"] = services.deep_link(code)
    return render(request, "portal/telegram_link.html", context)


@require_role("owner", "staff")
@require_POST
def unlink(request: HttpRequest) -> HttpResponse:
    user = request.user
    assert isinstance(user, User)  # noqa: S101
    services.unlink(user)
    messages.success(request, _("Telegram unlinked."))
    return redirect("notify:link")
