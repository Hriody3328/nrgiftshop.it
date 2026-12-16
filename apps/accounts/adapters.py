from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest
from django.urls import reverse
from django.utils import translation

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
