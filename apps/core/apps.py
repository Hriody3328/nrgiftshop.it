from datetime import timedelta

from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from . import checks, ratelimit, services, tick_registry  # noqa: F401

        tick_registry.register(
            "prune_jobruns",
            services.prune_jobruns,
            every=timedelta(hours=1),
            max_age=timedelta(hours=3),
            timeout=timedelta(minutes=2),
        )
        tick_registry.register(
            "prune_ratebuckets",
            ratelimit.prune,
            every=timedelta(hours=6),
            max_age=timedelta(hours=18),
            timeout=timedelta(minutes=2),
        )
