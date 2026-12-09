"""Login / logout / failed-login entries. Never writes the email address."""

from typing import Any

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver
from django.http import HttpRequest

from .context import client_ip_hash
from .services import log_activity


def _ip_hash(request: HttpRequest | None) -> str | None:
    return client_ip_hash(request) if request is not None else None


@receiver(user_logged_in)
def on_login(sender: Any, request: HttpRequest | None, user: Any, **kwargs: Any) -> None:
    log_activity("auth.login", actor=user, obj=user, ip_hash=_ip_hash(request))


@receiver(user_logged_out)
def on_logout(sender: Any, request: HttpRequest | None, user: Any, **kwargs: Any) -> None:
    if user is not None:
        log_activity("auth.logout", actor=user, obj=user, ip_hash=_ip_hash(request))


@receiver(user_login_failed)
def on_login_failed(
    sender: Any, credentials: Any, request: HttpRequest | None = None, **kwargs: Any
) -> None:
    # `credentials` holds the typed email: deliberately ignored.
    log_activity("auth.login_failed", actor=None, ip_hash=_ip_hash(request))
