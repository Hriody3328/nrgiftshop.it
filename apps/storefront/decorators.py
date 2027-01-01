"""Guards for the customer account pages (plan-007 S1)."""

from collections.abc import Callable
from functools import wraps
from typing import Any
from urllib.parse import urlencode

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse

from apps.accounts import reauth
from apps.accounts.models import Role

View = Callable[..., HttpResponse]


def _redirect(url: str) -> HttpResponse:
    response = HttpResponseRedirect(url)
    response["Cache-Control"] = "no-store"
    return response


def is_customer(request: HttpRequest) -> bool:
    user = request.user
    return bool(
        user.is_authenticated
        and user.role == Role.CUSTOMER
        and user.is_active
        and user.erased_at is None
    )


def accounts_enabled(view: View) -> View:
    """404 while customer accounts are switched off."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not settings.CUSTOMER_ACCOUNTS_ENABLED:
            raise Http404
        return view(request, *args, **kwargs)

    return wrapper


def customer_required(view: View) -> View:
    """Anonymous -> login?next=; staff / owner -> the login page, which says so; customers pass."""

    @wraps(view)
    @accounts_enabled
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not request.user.is_authenticated:
            query = urlencode({"next": request.get_full_path()})
            return _redirect(f"{reverse('storefront:login')}?{query}")
        if not is_customer(request):
            return _redirect(reverse("storefront:login"))
        return view(request, *args, **kwargs)

    return wrapper


def fresh_auth_required(view: View) -> View:
    """A recent proof of identity (S05); otherwise the confirm page, then back here."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not reauth.is_fresh(request):
            query = urlencode({"next": request.get_full_path()})
            return _redirect(f"{reverse('storefront:account_confirm')}?{query}")
        return view(request, *args, **kwargs)

    return wrapper
