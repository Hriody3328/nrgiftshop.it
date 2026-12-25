from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    name = "apps.payments"
    label = "payments"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from apps.accounts import privacy
        from apps.orders import hooks as orders_hooks

        from . import checks, emails, hooks
        from .privacy import PaymentsSection
        from .services import return_refunds

        privacy.register_section(PaymentsSection())
        orders_hooks.register_has_payment_in_flight(hooks.has_payment_in_flight)
        orders_hooks.register_void_open_attempts(hooks.void_open_attempts)
        orders_hooks.register_on_event(emails.on_event)
        orders_hooks.register_on_ledger_changed(return_refunds.sync_return_parts)
        orders_hooks.register_go_live_check(checks.go_live_gaps)
        # Ticks: webhooks, reconcile, sweep, purge, staff summary (WP4).
        from .tasks import register_tasks

        register_tasks()
