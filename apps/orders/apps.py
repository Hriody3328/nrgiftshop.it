from django.apps import AppConfig


class OrdersConfig(AppConfig):
    name = "apps.orders"
    label = "orders"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from datetime import timedelta

        from apps.catalogue import hooks as catalogue_hooks
        from apps.core import tick_registry

        from . import checks, hooks  # noqa: F401  (registers the system checks)
        from .catalogue_hooks import variants_on_orders
        from .services.expiry import expire_due
        from .services.handlers import grant_verified_on_delivery, revoke_verified_on_reversal
        from .services.maintenance import blank_hashes
        from .transitions import on_ledger_changed

        hooks.register_on_ledger_changed(on_ledger_changed)
        hooks.register_on_delivered(grant_verified_on_delivery)
        hooks.register_on_reversal(revoke_verified_on_reversal)
        catalogue_hooks.register_delete_blocker(variants_on_orders)
        # The reservation check (reserved = Σ active reservations) already lives in stock.checks.
        tick_registry.register(
            "orders_expire_due",
            expire_due,
            every=timedelta(minutes=1),
            max_age=timedelta(minutes=10),
            timeout=timedelta(minutes=2),
        )
        tick_registry.register(
            "orders_blank_hashes",
            blank_hashes,
            every=timedelta(hours=6),
            max_age=timedelta(hours=13),
            timeout=timedelta(minutes=5),
        )
