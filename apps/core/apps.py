from datetime import timedelta

from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from . import services, tick_registry

        tick_registry.register(
            "prune_jobruns",
            services.prune_jobruns,
            every=timedelta(hours=1),
            max_age=timedelta(hours=3),
            timeout=timedelta(minutes=2),
        )
