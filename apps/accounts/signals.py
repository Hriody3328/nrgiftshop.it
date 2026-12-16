"""allauth signal receivers (connected in `AccountsConfig.ready`)."""

import time
from typing import Any

from allauth.account.signals import password_changed, password_set
from django.conf import settings
from django.http import HttpRequest

from . import customer_services, reauth
from .models import Role, User

# A reset link proves control of the mailbox, not of the account: not a fresh authentication.
NOT_FRESH_METHODS = frozenset({"password_reset"})

# Set by `social.CustomerSocialAdapter.pre_social_login` on the request: the Google `auth_time`
# claim as an int, or None when Google sent none. Absent on a request that is no Google callback.
GOOGLE_AUTH_TIME_ATTR = "nr_google_auth_time"
# Set in the same place: True when the customer was already signed in as the very same account
# (a reauthentication round trip), read before allauth swaps the session user.
GOOGLE_REAUTH_ATTR = "nr_google_reauth"
AUTH_TIME_SKEW = 60  # seconds a clock may run ahead


def _google_step_is_fresh(request: HttpRequest, user: User) -> bool:
    """A Google step proves a recent sign-in only through the id_token `auth_time` claim (a live
    Google session alone proves nothing: it signs people in silently). Google sends the claim
    only on request, so without it the step counts only as the reauthentication round trip of
    the customer who was already signed in here; a plain login (anonymous -> signed in) never
    does. The confirm page asks Google for the consent screen and `max_age=0`, but both travel in
    the browser's query string and the server cannot check they were used (accepted residual,
    `.x/.ai-suggest-me/plan-007-followups.md`)."""
    auth_time = getattr(request, GOOGLE_AUTH_TIME_ATTR, None)
    if auth_time is not None:
        age = time.time() - auth_time
        return -AUTH_TIME_SKEW <= age <= settings.CUSTOMER_REAUTH_SECONDS
    return bool(getattr(request, GOOGLE_REAUTH_ATTR, False))


def on_authentication_step(
    sender: Any, request: HttpRequest, method: str, user: User, **kwargs: Any
) -> None:
    """Password and reauthentication steps stamp the session for customers (S05); a Google step
    only when it proves itself (see `_google_step_is_fresh`)."""
    if getattr(user, "role", None) != Role.CUSTOMER or method in NOT_FRESH_METHODS:
        return
    if method == "socialaccount" and not _google_step_is_fresh(request, user):
        return
    reauth.mark(request, user)


def on_password_set(sender: Any, request: HttpRequest, user: User, **kwargs: Any) -> None:
    customer_services.send_password_notice(user, "set")


def on_password_changed(sender: Any, request: HttpRequest, user: User, **kwargs: Any) -> None:
    customer_services.send_password_notice(user, "changed")


# Connected here (this module is imported from `AccountsConfig.ready`).
password_set.connect(on_password_set, dispatch_uid="accounts.password_set_mail")
password_changed.connect(on_password_changed, dispatch_uid="accounts.password_changed_mail")
