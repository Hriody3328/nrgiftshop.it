"""System checks for customer sign-in (plan-007)."""

from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Warning, register


@register()
def check_google_keys(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    if settings.CUSTOMER_ACCOUNTS_ENABLED and not settings.GOOGLE_OAUTH_CONFIGURED:
        return [
            Warning(
                "Customer accounts are enabled but GOOGLE_OAUTH_CLIENT_ID / "
                "GOOGLE_OAUTH_CLIENT_SECRET are not set: Google sign-in is off.",
                id="accounts.W001",
            )
        ]
    return []


@register()
def check_https_protocol(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """allauth builds the Google redirect URI with this scheme only when it is "https"."""
    if not settings.DEBUG and getattr(settings, "ACCOUNT_DEFAULT_HTTP_PROTOCOL", "http") != "https":
        return [
            Warning(
                "ACCOUNT_DEFAULT_HTTP_PROTOCOL is not 'https': the Google redirect URI "
                "may use http and be rejected.",
                id="accounts.W002",
            )
        ]
    return []
