from django.apps import AppConfig


class FulfilmentConfig(AppConfig):
    name = "apps.fulfilment"
    label = "fulfilment"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from apps.orders import hooks as orders_hooks

        from . import checks, hooks

        orders_hooks.register_ship_check(hooks.ship_check)
        orders_hooks.register_mail_extras(hooks.shipped_extras)
        orders_hooks.register_go_live_check(checks.go_live_gaps)
