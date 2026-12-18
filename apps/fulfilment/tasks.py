"""Tick tasks of the fulfilment app, registered in `FulfilmentConfig.ready()`. Each returns a
short detail for the tick log (counts only, no PII)."""

from datetime import timedelta

from apps.core import tick_registry

from .services import labels, purge


def fulfilment_purge() -> str:
    return f"files {purge.purge_label_files()}, bodies {purge.purge_webhook_bodies()}"


def fulfilment_void_orphans() -> str:
    stats = labels.void_orphans()
    return ", ".join(f"{k}={v}" for k, v in stats.items())


def register_tasks() -> None:
    tick_registry.register(
        "fulfilment_purge",
        fulfilment_purge,
        every=timedelta(days=1),
        max_age=timedelta(days=2),
        timeout=timedelta(minutes=5),
    )
    tick_registry.register(
        "fulfilment_void_orphans",
        fulfilment_void_orphans,
        every=timedelta(hours=1),
        max_age=timedelta(hours=3),
        timeout=timedelta(minutes=3),
    )
