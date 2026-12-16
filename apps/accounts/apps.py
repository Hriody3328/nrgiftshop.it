from datetime import timedelta

from django.apps import AppConfig


def clear_expired_sessions() -> None:
    """Daily tick: Django's `clearsessions` logic (expired rows hold names and ids, R14)."""
    from importlib import import_module

    from django.conf import settings

    import_module(settings.SESSION_ENGINE).SessionStore.clear_expired()


class AccountsConfig(AppConfig):
    name = "apps.accounts"
    label = "accounts"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from allauth.account.signals import authentication_step_completed

        from apps.core import tick_registry

        from . import checks, privacy, signals  # noqa: F401  (registers the system checks)
        from .privacy_section import AccountsSection

        privacy.register_section(AccountsSection())
        authentication_step_completed.connect(
            signals.on_authentication_step, dispatch_uid="accounts.reauth_stamp"
        )
        tick_registry.register(
            "accounts_clearsessions",
            clear_expired_sessions,
            every=timedelta(days=1),
            max_age=timedelta(days=2),
            timeout=timedelta(minutes=5),
        )
