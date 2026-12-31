"""Change password and "Forgot your password?" in the portal's dialog (owner 2026-12-31: "like
the offers' password step").

Thin: the forms, the rate limits and the finish are allauth's own (`ChangePasswordForm`, the
project's reset form from ACCOUNT_FORMS, the "change_password" / "reset_password" limits,
`finalize_password_change`), exactly what /accounts/password/change/ and /reset/ run. Only the
page around them differs. A direct visit (no `?modal=1`) goes to allauth's page."""

from allauth.account import app_settings as account_settings
from allauth.account.forms import ChangePasswordForm
from allauth.account.forms import ResetPasswordForm as AllauthResetPasswordForm
from allauth.account.internal import flows
from allauth.core import ratelimit
from allauth.utils import get_form_class
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.accounts.permissions import require_role

from .dialogs import in_modal
from .views import PORTAL_ROLES

TEMPLATE = "portal/partials/_password_change.html"
RESET_TEMPLATE = "portal/partials/_password_reset.html"


def _private(response: HttpResponse) -> HttpResponse:
    patch_cache_control(response, no_store=True, private=True)
    response["Referrer-Policy"] = "same-origin"
    return response


@require_role(*PORTAL_ROLES)
@sensitive_post_parameters("oldpassword", "password1", "password2")
@require_http_methods(["GET", "POST"])
def password_change(request: HttpRequest) -> HttpResponse:
    if not in_modal(request):
        return redirect("account_change_password")
    if not request.user.has_usable_password():  # no password yet: allauth's "set" page
        response = HttpResponse(status=204)
        response["HX-Redirect"] = reverse("account_set_password")
        return response
    action = reverse("portal:password_change") + "?modal=1"
    context = {"action": action, "error": ""}
    if request.method != "POST":
        context["form"] = ChangePasswordForm(user=request.user)
        return _private(render(request, TEMPLATE, context))
    # the same counter (5 a minute per user) as allauth's own page
    if not ratelimit.consume(request, action="change_password", user=request.user):
        context["form"] = ChangePasswordForm(user=request.user)
        context["error"] = _("Too many attempts. Wait a minute and try again.")
        return _private(render(request, TEMPLATE, context, status=429))
    form = ChangePasswordForm(data=request.POST, user=request.user)
    if not form.is_valid():
        context["form"] = form
        return _private(render(request, TEMPLATE, context, status=422))
    form.save()
    if flows.password_change.finalize_password_change(request, form.user):
        # ACCOUNT_LOGOUT_ON_PASSWORD_CHANGE: signed out, the login page shows allauth's message
        response = HttpResponse(status=204)
        response["HX-Redirect"] = reverse("account_login")
        return response
    # allauth queued "Password successfully changed." for the next page: the dialog says it now
    list(messages.get_messages(request))
    context["done"] = True
    return _private(render(request, TEMPLATE, context))


@require_role(*PORTAL_ROLES)
@require_http_methods(["GET", "POST"])
def password_reset(request: HttpRequest) -> HttpResponse:
    """The reset link for the signed-in user's own email: one tap, nothing to type. The same
    form, mail and limits as allauth's reset page (20 a minute per IP, 1 a minute per email)."""
    if not in_modal(request):
        return redirect("account_reset_password")
    email = request.user.email
    context = {
        "action": reverse("portal:password_reset") + "?modal=1",
        "back": reverse("portal:password_change") + "?modal=1",
        "email": email,
        "error": "",
    }
    if request.method != "POST":
        return _private(render(request, RESET_TEMPLATE, context))
    if not ratelimit.consume(request, action="reset_password", key=email.lower()):
        context["error"] = _("A link was sent a moment ago. Wait a minute and try again.")
        return _private(render(request, RESET_TEMPLATE, context, status=429))
    form_class = get_form_class(account_settings.FORMS, "reset_password", AllauthResetPasswordForm)
    form = form_class(data={"email": email})
    if not form.is_valid():  # the account's own address: only a broken one lands here
        context["error"] = " ".join(form.errors.get("email", [])) or _("Not possible now.")
        return _private(render(request, RESET_TEMPLATE, context, status=422))
    form.save(request)
    context["done"] = True
    return _private(render(request, RESET_TEMPLATE, context))
