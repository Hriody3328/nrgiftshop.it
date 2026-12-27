"""Google sign-in for customers only (plan-007 §2.1).

Every refusal happens in `pre_social_login`, which allauth calls after the SocialAccount lookup
and before anyone is logged in or out. Logs carry a reason code, never an email or a name (S10)."""

import logging
from typing import Any, NoReturn

from allauth.account.internal.emailkit import valid_email_or_none
from allauth.account.models import EmailAddress
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.core.internal.datakit import parse_bool_safely
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import HttpRequest
from django.shortcuts import redirect
from django.utils import translation
from django.utils.translation import gettext as _

from apps.audit.services import log_activity

from . import customer_services, legal_hooks, signals
from .adapters import LANGUAGE_SESSION_KEY, valid_language
from .models import Role, User

logger = logging.getLogger(__name__)

PROVIDER = "google"
NAME_MAX = 150


def _is_live_customer(user: User) -> bool:
    return user.role == Role.CUSTOMER and user.is_active and user.erased_at is None


def _refuse(request: HttpRequest, reason: str) -> NoReturn:
    """Log the code, tell the person neutrally, send them back to the shop login."""
    log_activity("customer.login_refused", actor=None, data={"reason": reason})
    session = getattr(request, "session", None)
    language = valid_language(session.get(LANGUAGE_SESSION_KEY)) if session is not None else None
    with translation.override(language or settings.LANGUAGE_CODE):
        messages.error(
            request,
            _("We could not sign you in with Google. Please try again or contact the shop."),
            fail_silently=True,
        )
        response = redirect("storefront:login")
    raise ImmediateHttpResponse(response)


def _verified_email(sociallogin: SocialLogin) -> str | None:
    """The lower-case Google email, only when Google says it is verified."""
    for address in sociallogin.email_addresses:
        if address.verified and address.email:
            return address.email.strip().lower()
    return None


def _trim_extra_data(sociallogin: SocialLogin) -> None:
    """Keep only the email and its verified flag: no sub, picture, locale or profile link (S03).
    `lookup()` already saved the full payload of an existing account, so update the row too."""
    raw = sociallogin.account.extra_data or {}
    verified = parse_bool_safely(raw.get("email_verified", raw.get("verified_email")))
    trimmed = {"email": raw.get("email"), "email_verified": verified}
    sociallogin.account.extra_data = trimmed
    if sociallogin.account.pk:
        SocialAccount.objects.filter(pk=sociallogin.account.pk).update(extra_data=trimmed)


def _auth_time(raw: dict[str, Any]) -> int | None:
    """The id_token `auth_time` claim (seconds since the epoch) when it is a plain number."""
    value = raw.get("auth_time")
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        return int(float(value))
    except (ValueError, OverflowError):
        return None


class CustomerSocialAdapter(DefaultSocialAccountAdapter):
    def pre_social_login(self, request: HttpRequest, sociallogin: SocialLogin) -> None:
        # Read the freshness claim before the trim drops it (the signal handler uses it).
        setattr(
            request,
            signals.GOOGLE_AUTH_TIME_ATTR,
            _auth_time(sociallogin.account.extra_data or {}),
        )
        _trim_extra_data(sociallogin)  # first: also true for a login refused below
        if sociallogin.state.get("process", "login") != "login":
            _refuse(request, "process_refused")  # connect / redirect skip the login step
        if not settings.CUSTOMER_ACCOUNTS_ENABLED:
            _refuse(request, "disabled")
        email = _verified_email(sociallogin)
        if email is None:
            _refuse(request, "email_unverified")

        candidate: User | None = None  # an existing customer to connect this Google account to
        if sociallogin.is_existing:
            target: int | None = sociallogin.user.pk
            if not _is_live_customer(sociallogin.user):
                _refuse(request, "not_customer")
        else:
            found = User.objects.filter(email__iexact=email).first()
            if found is None:
                target = None  # a new customer
            else:
                if found.role != Role.CUSTOMER:
                    _refuse(request, "staff_email")
                if not _is_live_customer(found):
                    _refuse(request, "inactive")
                if SocialAccount.objects.filter(user=found, provider=PROVIDER).exists():
                    _refuse(request, "other_google")
                candidate = found
                target = found.pk

        current = request.user
        if current.is_authenticated and current.pk != target:
            _refuse(request, "switch_refused")  # S04: never switch account through Google
        setattr(request, signals.GOOGLE_REAUTH_ATTR, bool(current.is_authenticated))

        if candidate is not None:
            self._connect(request, sociallogin, candidate, email)

    def _connect(
        self, request: HttpRequest, sociallogin: SocialLogin, user: User, email: str
    ) -> None:
        """Link the Google account to the customer who already has this email. allauth's
        `connect()` creates no EmailAddress, and the link must not leave an old password open
        to someone who only knew the email (account pre-hijacking, R7)."""
        refusal = ""
        with transaction.atomic():
            # `user` was read unlocked: lock the row (step 6b) and re-check it, because
            # `connect()` saves the whole row and would revive an account closed since.
            row = User.objects.select_for_update(no_key=True).filter(pk=user.pk).first()
            if row is None or not _is_live_customer(row):
                refusal = "inactive"
            elif SocialAccount.objects.filter(user=row, provider=PROVIDER).exists():
                refusal = "other_google"
            else:
                had_verified = EmailAddress.objects.filter(user=row, verified=True).exists()
                sociallogin.connect(request, row)
                EmailAddress.objects.filter(user=row, primary=True).exclude(
                    email__iexact=email
                ).update(primary=False)
                EmailAddress.objects.update_or_create(
                    user=row,
                    email__iexact=email,
                    defaults={"email": email, "verified": True, "primary": True},
                )
                if row.has_usable_password() and not had_verified:
                    row.set_unusable_password()
                    row.save(update_fields=["password"])
                log_activity("customer.google_connected", actor=row, obj=row)
        if refusal:  # outside the transaction: the refusal log must survive
            _refuse(request, refusal)

    def is_open_for_signup(self, request: HttpRequest, sociallogin: SocialLogin) -> bool:
        return bool(
            settings.CUSTOMER_ACCOUNTS_ENABLED
            and settings.CUSTOMER_SIGNUP_OPEN
            and sociallogin.account.provider == PROVIDER
        )

    def populate_user(self, request: HttpRequest, sociallogin: SocialLogin, data: dict[str, Any]):  # type: ignore[no-untyped-def]
        """Fill a new customer. `username=""` (not None): allauth's username check calls string
        methods on it and would raise on None; `save_user` turns it into NULL (R1)."""
        user = sociallogin.user
        assert user is not None  # noqa: S101
        user.email = (valid_email_or_none(data.get("email")) or "").lower()
        # Google's common fields have no `name`: read it from the payload (before it is trimmed).
        name = str(sociallogin.account.extra_data.get("name") or "").strip()
        if not name:
            name = f"{data.get('first_name') or ''} {data.get('last_name') or ''}".strip()
        user.full_name = name[:NAME_MAX]
        user.username = ""
        user.role = Role.CUSTOMER
        user.is_staff = False
        session = getattr(request, "session", None)
        chosen = valid_language(session.get(LANGUAGE_SESSION_KEY)) if session is not None else None
        user.language = chosen or settings.LANGUAGE_CODE
        user.set_unusable_password()
        return user

    def save_user(self, request: HttpRequest, sociallogin: SocialLogin, form: Any = None):  # type: ignore[no-untyped-def]
        with transaction.atomic():
            user = sociallogin.user
            assert user is not None  # noqa: S101
            # process_signup wrote "" when the username failed its check; the column wants NULL.
            user.username = None
            user.set_unusable_password()
            saved = super().save_user(request, sociallogin, form)
            shown = legal_hooks.shown_privacy_code(getattr(request, "session", None))
            customer_services.on_google_signup(saved, privacy_version=shown)
        session = getattr(request, "session", None)
        if session is not None:
            session.pop(legal_hooks.PRIVACY_SHOWN_KEY, None)  # used up by this sign-up
        return saved

    def on_authentication_error(
        self,
        request: HttpRequest,
        provider: Any,
        error: Any = None,
        exception: Any = None,
        extra_context: Any = None,
    ) -> None:
        """Log the error code only; the exception text could carry tokens or addresses."""
        code = str(getattr(error, "value", error) or "error")[:40]
        try:
            log_activity("customer.google_error", actor=None, data={"code": code})
        except Exception:  # never turn a login error page into a 500
            logger.warning("customer.google_error could not be logged", exc_info=False)
