from django.apps import AppConfig


class StockConfig(AppConfig):
    name = "apps.stock"
    label = "stock"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # stock sits above the catalogue, which reaches it only through these hooks.
        from apps.catalogue import hooks

        from .catalogue_hooks import on_variant_created, variants_in_use

        hooks.register_variant_created(on_variant_created)
        hooks.register_delete_blocker(variants_in_use)

        from . import checks
        from .tasks import register_tasks

        checks.register_default_checks()
        register_tasks()
