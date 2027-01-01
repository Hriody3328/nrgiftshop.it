import logging
import time
from typing import Any

from allauth.account.adapter import get_adapter
from allauth.account.forms import LoginForm as AllauthLoginForm
from allauth.account.forms import ResetPasswordForm as AllauthResetPasswordForm
from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest
from django.urls import NoReverseMatch, reverse
from django.utils import translation
from django.utils.translation import gettext_lazy as _

from apps.core.hosts import face

from .host_rules import kind_allowed
from .language import STAFF_LANGUAGE, is_staff_role

logger = logging.getLogger(__name__)

# Every reset request takes at least this long (no timing oracle, S11). The reset mail is sent
# inline over SMTP, so the floor sits above a normal SMTP send (fix round 2); a send failure is
# swallowed, so a known address never answers differently (500) from an unknown one.
RESET_MIN_SECONDS = 2.0
GOOGLE_HINT_COOLDOWN = 60  # seconds between two "use Google" mails to one account (S11)


class LoginForm(AllauthLoginForm):
    """allauth's login form, with a clear label on the one box for the email or the username."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["login"]
        field.label = _("Email or username")
        field.widget.attrs.update(
            {
                "placeholder": _("Email or username"),
                "autocomplete": "username",  # password managers fill the saved login name here
                "autocapitalize": "none",
                "spellcheck": "false",
            }
        )


class ResetPasswordForm(AllauthResetPasswordForm):
    """Public reset lookup by the user's own email only: an active account whose `User.email`
    matches. Stray allauth EmailAddress rows can never select an account."""

    def clean_email(self) -> str:
        from .models import User

        email = self.cleaned_data["email"].strip().lower()
        email = get_adapter().clean_email(email)
        self.users = list(User.objects.filter(email__iexact=email, is_active=True)[:1])
        return self.cleaned_data["email"]

    def save(self, request: HttpRequest, **kwargs: Any) -> str:
        """A usable password (and every staff account) gets allauth's reset link. A customer
        without a password gets the "use Continue with Google" mail instead. The screen is the
        same either way (S11)."""
        started = time.monotonic()
        try:
            return self._save(request, **kwargs)
        finally:
            remaining = RESET_MIN_SECONDS - (time.monotonic() - started)
            if remaining > 0:  # a known and an unknown email take the same time
                time.sleep(remaining)

    def _save(self, request: HttpRequest, **kwargs: Any) -> str:
        from .models import Role

        everyone = self.users
        # Each site mails only its own kind of account (plan-028); the screen stays the same.
        here = [u for u in everyone if kind_allowed(u, face(request))]
        if len(here) != len(everyone):
            logger.info("password reset mail not sent: account of the other site")
        link_users = [u for u in here if u.role != Role.CUSTOMER or u.has_usable_password()]
        google_only = [u for u in here if u not in link_users]
        self.users = link_users
        email = self.cleaned_data["email"]
        # Owner and staff get their link mail in English (the portal is English only).
        language = STAFF_LANGUAGE if any(is_staff_role(u) for u in link_users) else None
        try:
            with translation.override(language or translation.get_language()):
                email = super().save(request, **kwargs)
        except Exception as exc:
            _log_send_failure(exc)
        finally:
            self.users = everyone
        for user in google_only:
            try:
                _send_google_hint(user)
            except Exception as exc:
                _log_send_failure(exc)
        return email


def _log_send_failure(exc: Exception) -> None:
    """The class name only: SMTP errors can carry the recipient address."""
    logger.warning("password reset mail not sent: %s", type(exc).__name__)


def _send_google_hint(user: Any) -> None:
    """One mail per customer per minute; a second request inside it sends nothing."""
    if not cache.add(f"pwreset:g:{user.pk}", 1, GOOGLE_HINT_COOLDOWN):
        return
    language = user.language if user.language in dict(settings.LANGUAGES) else "it"
    with translation.override(language):
        try:
            login_url = settings.SITE_URL.rstrip("/") + reverse("storefront:login")
        except NoReverseMatch:  # the shop login route is not mounted
            login_url = settings.SITE_URL
        get_adapter().send_mail(
            "account/email/google_only",
            user.email,
            {"user": user, "login_url": login_url, "SITE_URL": settings.SITE_URL},
        )
