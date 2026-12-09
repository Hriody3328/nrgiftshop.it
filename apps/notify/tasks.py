from datetime import timedelta

from apps.core import tick_registry

from . import selectors, services


def send_outbox_task() -> str:
    return f"sent {services.send_outbox()}"


def register_tasks() -> None:
    tick_registry.register(
        "send_outbox",
        send_outbox_task,
        every=timedelta(minutes=1),
        max_age=timedelta(minutes=10),
        timeout=timedelta(minutes=2),
    )
    tick_registry.register(
        "telegram_poll",
        services.poll_telegram,
        every=timedelta(minutes=1),
        max_age=timedelta(minutes=10),
        timeout=timedelta(minutes=2),
    )
    tick_registry.set_owner_chat_provider(selectors.owner_chat_ids)
