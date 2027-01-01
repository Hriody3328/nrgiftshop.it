from typing import Any
from urllib.parse import urlsplit

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core import context
from allauth.core.exceptions import ImmediateHttpResponse
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import HttpRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import translation
from django.utils.crypto import get_random_string
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core.hosts import Face, face, portal_url, shop_url, split_enabled

from .host_rules import kind_allowed

LANGUAGE_SESSION_KEY = "nr_lang"  # the shop language the visitor was browsing (login page GET)


def valid_language(code: object) -> str | None:
    """`code` when it is one of the site languages, else None."""
    return code if isinstance(code, str) and code in dict(settings.LANGUAGES) else None


def user_display(user) -> str:  # type: ignore[no-untyped-def]
    """Name shown in allauth messages: the full name, else the email (never "user#12")."""
    return (getattr(user, "full_name", "") or "").strip() or user.email


def _is_customer(request: HttpRequest) -> bool:
    user = request.user
    return bool(user.is_authenticated and getattr(user, "role", None) == "customer")


def customer_language(request: HttpRequest) -> str:
    """Language for a customer URL: the shop language browsed at login, else the account's."""
    session = getattr(request, "session", None)
    chosen = valid_language(session.get(LANGUAGE_SESSION_KEY)) if session is not None else None
    return chosen or valid_language(getattr(request.user, "language", None)) or "it"


def reverse_in(request: HttpRequest, name: str) -> str:
    """Reverse a storefront (i18n) route under the customer's language."""
    with translation.override(customer_language(request)):
        return reverse(name)


class ClosedAccountAdapter(DefaultAccountAdapter):
    """Local signup stays closed (customers join only through Google); the owner creates staff.

    `next` always wins: allauth uses an explicit redirect url, then `?next=`, and only then the
    methods below (account/utils.py get_login_redirect_url)."""

    def get_login_redirect_url(self, request: HttpRequest) -> str:
        if _is_customer(request):
            return reverse_in(request, settings.CUSTOMER_HOME_URL_NAME)
        return super().get_login_redirect_url(request)

    def get_logout_redirect_url(self, request: HttpRequest) -> str:
        """Leaving the portal ends at the staff login, never in the shop."""
        user = request.user
        staff = user.is_authenticated and not _is_customer(request)
        if staff or face(request) is Face.PORTAL:
            return reverse("account_login")
        return super().get_logout_redirect_url(request)

    def is_safe_url(self, url: str) -> bool:
        """`next` stays on the site in use: allauth would accept every allowed host."""
        if not split_enabled():
            return super().is_safe_url(url)
        request = context.request
        return url_has_allowed_host_and_scheme(
            url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        )

    def authenticate(self, request: HttpRequest, **credentials: Any) -> Any:
        """An account of the other site gets the answer of a wrong password, by the very same
        path (message, login limits, number of password hashes): its password is swapped for a
        random one before anything is checked, so nothing tells that it was right."""
        here = face(request)
        if here is not Face.SINGLE and self._of_the_other_site(here, credentials):
            credentials["password"] = get_random_string(40)
        user = super().authenticate(request, **credentials)
        return user if user is None or kind_allowed(user, here) else None

    @staticmethod
    def _of_the_other_site(here: Face, credentials: dict[str, Any]) -> bool:
        from apps.accounts.models import User

        names = [str(credentials[k]).strip() for k in ("email", "username") if credentials.get(k)]
        match = Q()
        for name in names:
            match |= Q(email__iexact=name) | Q(username__iexact=name)
        found = User.objects.filter(match).only("role") if names else []
        return any(not kind_allowed(user, here) for user in found)

    def _get_login_attempts_cache_key(self, request: HttpRequest, **credentials: Any) -> str:
        """Failed logins are counted per site and login name. allauth uses the raw Host header,
        whose port and letter case an attacker can vary to start a fresh count every time."""
        login = str(credentials.get("email", credentials.get("username", ""))).lower()
        return f"{face(request)}:{login}"

    def get_reset_password_from_key_url(self, key: str) -> str:
        """The mailed link uses the configured address, never the Host header's port."""
        url = super().get_reset_password_from_key_url(key)
        here = face(self.request)
        if here is Face.SINGLE:
            return url
        path = urlsplit(url).path
        return portal_url(path) if here is Face.PORTAL else shop_url(path)

    def login(self, request: HttpRequest, user: Any) -> None:
        """Every way in (password, 2FA, Google) ends here: the last check of the site rule."""
        if not kind_allowed(user, face(request)):
            raise ImmediateHttpResponse(redirect("account_login"))
        super().login(request, user)

    def get_signup_redirect_url(self, request: HttpRequest) -> str:
        if _is_customer(request):
            return reverse_in(request, "storefront:account_profile") + "?welcome=1"
        return super().get_signup_redirect_url(request)

    def get_password_change_redirect_url(self, request: HttpRequest) -> str:
        if _is_customer(request):
            return reverse_in(request, "storefront:account_settings")
        return super().get_password_change_redirect_url(request)

    def is_open_for_signup(self, request: HttpRequest) -> bool:
        return False

    def populate_username(self, request: HttpRequest, user) -> None:  # type: ignore[no-untyped-def]
        """Usernames are optional and set by the owner; never invent one from the email."""
        return None

    def set_password(self, user, password: str) -> None:  # type: ignore[no-untyped-def]
        """Write only the password, on a locked fresh row, and only if the account is still
        active and its stored hash is the one this request saw. A stale request user can then
        never overwrite what the owner changed (role, active flag) or revive a closed account."""
        from apps.accounts.models import User

        with transaction.atomic():
            row = (
                User.objects.select_for_update(no_key=True)
                .only("password", "is_active")
                .filter(pk=user.pk)
                .first()
            )
            if row is None or not row.is_active or row.password != user.password:
                raise PermissionDenied("The account changed; start again.")
            user.set_password(password)
            user.save(update_fields=["password"])
