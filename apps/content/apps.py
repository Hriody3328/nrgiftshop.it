from django.apps import AppConfig


class ContentConfig(AppConfig):
    name = "apps.content"
    label = "content"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from apps.accounts import privacy

        from .privacy import ContentSection
        from .tasks import register_tasks

        privacy.register_section(ContentSection())
        register_tasks()
