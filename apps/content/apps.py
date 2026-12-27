from django.apps import AppConfig


class ContentConfig(AppConfig):
    name = "apps.content"
    label = "content"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from django.utils import timezone

        from apps.accounts import legal_hooks, privacy

        from . import page_selectors
        from .privacy import ContentSection
        from .tasks import register_tasks

        privacy.register_section(ContentSection())
        register_tasks()
        legal_hooks.register_privacy_code(lambda: page_selectors.live_codes(timezone.now()).privacy)
