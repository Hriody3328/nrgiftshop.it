from django.apps import AppConfig


class OrdersConfig(AppConfig):
    name = "apps.orders"
    label = "orders"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from datetime import timedelta

        from django.contrib.auth.signals import user_logged_in

        from apps.accounts import privacy
        from apps.catalogue import hooks as catalogue_hooks
        from apps.core import tick_registry
        from apps.shop import hooks as shop_hooks

        from . import account_signals, checks, emails, hooks  # noqa: F401  (registers the system checks)
        from .cart import signals as cart_signals
        from .cart.services import prune_stale
        from .catalogue_hooks import variants_on_orders
        from .privacy import OrdersSection
        from .services.counter_paypal import complete_if_paid
        from .services.expiry import expire_due
        from .services.handlers import grant_verified_on_delivery, revoke_verified_on_reversal
        from .services.maintenance import blank_hashes, redact_sent_order_links
        from .services.settings_guard import guard_manual_confirm_off
        from .services.tax_free import review_on_ledger_change
        from .transitions import on_ledger_changed

        privacy.register_section(OrdersSection())
        shop_hooks.register_payments_guard(guard_manual_confirm_off)
        hooks.register_on_ledger_changed(on_ledger_changed)
        hooks.register_on_ledger_changed(review_on_ledger_change)
        hooks.register_on_ledger_changed(complete_if_paid)  # plan-024: last, after any flag
        hooks.register_on_delivered(grant_verified_on_delivery)
        hooks.register_on_reversal(revoke_verified_on_reversal)
        hooks.register_on_event(emails.on_event)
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
        tick_registry.register(
            "orders_redact_links",
            redact_sent_order_links,
            every=timedelta(days=1),
            max_age=timedelta(days=2),
            timeout=timedelta(minutes=5),
        )
        tick_registry.register(
            "orders_prune_carts",
            prune_stale,
            every=timedelta(days=1),
            max_age=timedelta(days=2),
            timeout=timedelta(minutes=5),
        )
        user_logged_in.connect(
            cart_signals.on_user_logged_in, dispatch_uid="orders.cart.merge_on_login"
        )
        user_logged_in.connect(
            account_signals.on_user_logged_in, dispatch_uid="orders.link_guest_orders_on_login"
        )
