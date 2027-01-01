"""Shop login (allauth LoginView on the storefront layout) and the "confirm it's you" page."""

from typing import Any

from allauth.account.views import LoginView
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language
from django.views.decorators.http import require_http_methods

from apps.accounts.adapters import LANGUAGE_SESSION_KEY
from apps.accounts.legal_hooks import remember_privacy_code
from apps.storefront.context_processors import shell_for
from apps.storefront.decorators import customer_required, is_customer

from .account import page
from .checkout import harden


class CustomerLoginView(LoginView):
    """allauth's login logic, rendered in the shop layout. Authenticated visitors, `next`, the
    rate limits and the redirects are all allauth's; this class adds the language note and the
    storefront hardening headers."""

    template_name = "storefront/account/login.html"

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not settings.CUSTOMER_ACCOUNTS_ENABLED:
            raise Http404
        if request.method in ("GET", "HEAD"):
            # the Google callback and the reset pages live under /accounts/ (no language prefix)
            request.session[LANGUAGE_SESSION_KEY] = get_language()
            # a Google sign-up from here stores the privacy text shown on this page
            remember_privacy_code(request.session, shell_for(request).pages.codes.privacy)
            if (
                request.user.is_authenticated
                and not is_customer(request)
                and "next" not in request.GET
            ):
                # one browser holds one login: say so instead of jumping to the portal
                return page(request, "storefront/account/staff_here.html", {"page_key": "auth"})
        return harden(super().dispatch(request, *args, **kwargs))

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_key="auth",
            next=ctx.get("redirect_field_value") or "",
            google_enabled=settings.GOOGLE_OAUTH_CONFIGURED,
            signup_open=settings.CUSTOMER_SIGNUP_OPEN,
            open_email=self.request.method == "POST",
        )
        return ctx


login = CustomerLoginView.as_view()


def safe_next(request: HttpRequest, fallback: str) -> str:
    target = request.GET.get("next", "")
    ok = url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )
    return target if target and ok else fallback


@customer_required
@require_http_methods(["GET", "HEAD"])
def confirm(request: HttpRequest) -> HttpResponse:
    """Prove it's you again (S05): Google (reauthenticate) or the password, then back to `next`."""
    target = safe_next(request, reverse("storefront:account_settings"))
    ctx = {
        "next": target,
        "google_enabled": settings.GOOGLE_OAUTH_CONFIGURED,
        "has_password": request.user.has_usable_password(),
    }
    return page(request, "storefront/account/confirm.html", ctx)
