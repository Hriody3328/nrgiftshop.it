"""Tick tasks of the payments app, registered in `PaymentsConfig.ready()`. Each returns a short
detail for the tick log (counts only, no PII)."""

from datetime import timedelta

from apps.core import tick_registry

from .services import reconcile, summary, sweep, webhooks


def payments_webhooks() -> str:
    return f"{webhooks.process_due_events()} events"


def payments_reconcile() -> str:
    stats = reconcile.run_reconcile()
    return ", ".join(f"{k}={v}" for k, v in stats.items() if v)


def payments_sweep() -> str:
    stats = sweep.run_sweep()
    return ", ".join(f"{k}={v}" for k, v in stats.items())


def payments_purge() -> str:
    return f"blanked {summary.purge_webhook_bodies()}"


def payments_staff_summary() -> str:
    return f"{summary.send_staff_money_summary()} lines"


def register_tasks() -> None:
    tick_registry.register(
        "payments_webhooks",
        payments_webhooks,
        every=timedelta(minutes=1),
        max_age=timedelta(minutes=30),
        timeout=timedelta(minutes=3),
    )
    tick_registry.register(
        "payments_reconcile",
        payments_reconcile,
        every=timedelta(minutes=5),
        max_age=timedelta(minutes=30),
        timeout=timedelta(minutes=3),
    )
    tick_registry.register(
        "payments_sweep",
        payments_sweep,
        every=timedelta(days=1),
        max_age=timedelta(days=2),
        timeout=timedelta(minutes=5),
    )
    tick_registry.register(
        "payments_purge",
        payments_purge,
        every=timedelta(days=1),
        max_age=timedelta(days=2),
        timeout=timedelta(minutes=5),
    )
    tick_registry.register(
        "payments_staff_summary",
        payments_staff_summary,
        every=timedelta(days=1),
        max_age=timedelta(days=2),
        timeout=timedelta(minutes=2),
    )
