"""Registry of periodic tasks. Apps register theirs in `AppConfig.ready()`.

Also holds the "owner Telegram chats" hook: core sits below notify, so notify registers
a provider here and the watchdog asks it, without core importing notify.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

TaskFunc = Callable[[], str | None]  # returns an optional short detail (no PII)


@dataclass(frozen=True)
class Task:
    name: str
    func: TaskFunc
    every: timedelta  # run when the last run started at least this long ago
    max_age: timedelta  # stale when there is no ok run within this time
    timeout: timedelta  # soft limit: a longer run is recorded as failed


_tasks: dict[str, Task] = {}
_owner_chat_provider: Callable[[], list[str]] | None = None


def register(
    name: str, func: TaskFunc, every: timedelta, max_age: timedelta, timeout: timedelta
) -> None:
    """Add (or replace) a task. `max_age` must be larger than `every`."""
    if max_age <= every:
        raise ValueError(f"max_age of {name} must be greater than every")
    _tasks[name] = Task(name, func, every, max_age, timeout)


def all_tasks() -> list[Task]:
    return list(_tasks.values())


def get_task(name: str) -> Task | None:
    return _tasks.get(name)


def unregister(name: str) -> None:
    _tasks.pop(name, None)


def set_owner_chat_provider(provider: Callable[[], list[str]] | None) -> None:
    global _owner_chat_provider
    _owner_chat_provider = provider


def owner_chat_ids() -> list[str]:
    return _owner_chat_provider() if _owner_chat_provider else []
