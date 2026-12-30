"""The password before a gated page (plan-008 R2), also inside the portal's dialog.

`password_first` replaces allauth's `reauthentication_required()` on views that also open in the
dialog. The gate itself is still allauth's: a full page request goes to the password page as
before. Only a dialog request (`?modal=1`) that hits the gate is answered here, with the password
form in the dialog. It posts to the same URL, so there is no `next` to check, and a right password
answers with a redirect to the GET of the form.

A POST that finds the password too old is NOT kept and replayed (allauth does that for full
pages): the dialog asks for the password and then shows a new, empty form.

A form that is a page of its own (the offers, owner 2026-12-30) passes `resume`: only the password
opens in the dialog, never the form. See `_page_form`."""

import json
from collections.abc import Callable
from functools import wraps
from typing import Any

from allauth.account.adapter import get_adapter
from allauth.account.decorators import reauthentication_required
from allauth.account.forms import ReauthenticateForm
from allauth.account.internal import flows
from allauth.core import ratelimit
from allauth.core.exceptions import ReauthenticationRequired
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters

from .dialogs import go_to, in_modal

FIELD = "password_step"  # marks the POST of the password form
RESUME = "resume"  # in it: a page form is waiting behind the dialog
SAVE_HEADER = "X-Password-Step"  # sent by a page form (hx-headers) that can show the dialog
View = Callable[..., HttpResponse]


def _form_again(request: HttpRequest) -> HttpResponse:
    return HttpResponseRedirect(request.get_full_path(), status=303)


def _url(request: HttpRequest, *, modal: bool) -> str:
    query = request.GET.copy()
    query.pop("modal", None)
    if modal:
        query["modal"] = "1"
    return f"{request.path}?{query.urlencode()}" if query else request.path


def _password_page(
    request: HttpRequest, done: Callable[[HttpRequest], HttpResponse] = _form_again
) -> HttpResponse:
    methods = {m["id"] for m in get_adapter().get_reauthentication_methods(request.user)}
    if "reauthenticate" not in methods:  # no password on the account: allauth's own pages
        response = HttpResponse(status=204)
        response["HX-Redirect"] = request.path
        return response
    sent = request.method == "POST"
    typed = sent and FIELD in request.POST
    error, status = "", 200
    if typed:
        # the same counter as allauth's own password page
        if not ratelimit.consume(request, action="reauthenticate", user=request.user):
            error, status = _("Too many attempts. Wait a minute and try again."), 429
        else:
            form = ReauthenticateForm(request.POST, user=request.user)
            if form.is_valid():
                flows.reauthentication.reauthenticate_by_password(request)
                return done(request)
            error, status = " ".join(form.errors.get("password", [])), 422
    context = {
        "action": _url(request, modal=True),
        "field": FIELD,
        "error": error,
        "expired": sent and not typed,
        "resume": _is_page_save(request) or (typed and RESUME in request.POST),
        "other_url": request.path if len(methods) > 1 else "",
    }
    response = render(request, "portal/partials/_password_step.html", context, status=status)
    patch_cache_control(response, no_store=True, private=True)
    response["Referrer-Policy"] = "same-origin"
    return response


def _is_page_save(request: HttpRequest) -> bool:
    """Save of a page form, sent by htmx from a page that has the dialog. Not asked by HX-Request:
    HtmxBoostMiddleware takes that header off a boosted form."""
    return (
        request.method == "POST"
        and request.headers.get(SAVE_HEADER) == "1"
        and not in_modal(request)
    )


def _page_form(
    request: HttpRequest, view: Callable[[HttpRequest], HttpResponse], token: Callable[[], str]
) -> HttpResponse:
    """The gate of a form that is a page of its own; only the password is in the dialog.

    - its link (`?modal=1`): the password if it is needed, then the page;
    - its Save after the password ran out: nothing is saved or kept here. The page stays as it is
      behind the dialog; the right password answers with a new issue time (`token`) and the page
      sends its form again (catalogue.js, `peGateOpen`)."""

    def done(request: HttpRequest) -> HttpResponse:
        if RESUME not in request.POST:
            return go_to(_url(request, modal=False))
        response = HttpResponse(status=204)
        response["HX-Trigger"] = json.dumps(
            {"peModalClose": True, "peGateOpen": {"issued": token()}}
        )
        patch_cache_control(response, no_store=True, private=True)
        return response

    @reauthentication_required()
    def step(request: HttpRequest) -> HttpResponse:
        return done(request) if in_modal(request) else view(request)

    try:
        return step(request)
    except ReauthenticationRequired:
        response = _password_page(request, done)
    if _is_page_save(request):
        response["HX-Retarget"] = "#pe-modal-body"
        response["HX-Reswap"] = "innerHTML"
        response["HX-Push-Url"] = "false"
    return response


def password_first(
    view: View | None = None,
    *,
    allow_get: bool = False,
    resume: Callable[..., str] | None = None,
) -> Any:
    """Put it under `require_role`: a role that may not open the page never sees the password.

    `allow_get=True` (the user pages, owner 2026-12-29): the form opens without the password and
    only its POST asks for it, as allauth's `allow_get` does for a full page. In the dialog the
    password then comes before a new, empty form (the POST is not kept).

    `resume` (called with the view's own arguments, gives a new `issued` value): the form is a
    page, only the password opens in the dialog (`_page_form`)."""
    if view is None:
        return lambda v: password_first(v, allow_get=allow_get, resume=resume)
    gated = reauthentication_required(allow_get=allow_get)(view)

    @wraps(view)
    @sensitive_post_parameters("password")
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if resume is not None and (in_modal(request) or _is_page_save(request)):
            return _page_form(
                request, lambda r: view(r, *args, **kwargs), lambda: resume(*args, **kwargs)
            )
        if not in_modal(request):
            if request.method == "POST" and FIELD in request.POST:
                # sent without htmx: allauth would keep the whole POST, password too, in the session
                return HttpResponseRedirect(request.path, status=303)
            return gated(request, *args, **kwargs)

        if allow_get and request.method == "GET":
            return view(request, *args, **kwargs)

        @reauthentication_required()
        def step(request: HttpRequest) -> HttpResponse:
            if request.method == "POST" and FIELD in request.POST:
                return _form_again(request)  # sent twice: the first one already opened the gate
            return view(request, *args, **kwargs)

        try:
            return step(request)
        except ReauthenticationRequired:
            return _password_page(request)

    return wrapper
