from django.apps import AppConfig


class NotifyConfig(AppConfig):
    name = "apps.notify"
    label = "notify"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from .tasks import register_tasks

        register_tasks()

        from apps.shop import hooks

        from .shop_alerts import alert_owners_on_payments_change

        hooks.register_settings_changed(alert_owners_on_payments_change)

        from apps.accounts import hooks as account_hooks

        from .services import on_user_deactivated

        account_hooks.register_user_deactivated(on_user_deactivated)
