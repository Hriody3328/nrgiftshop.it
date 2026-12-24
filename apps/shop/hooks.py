"""Plug-in points: shop imports no higher app. notify registers an owner alert in `ready()`."""

from collections.abc import Callable
from typing import Any

# (section, actor_id, changes) -> None. `changes` maps a field to [old, new].
SettingsChangedHook = Callable[[str, int | None, dict[str, list[Any]]], None]

_settings_changed: list[SettingsChangedHook] = []


def register_settings_changed(fn: SettingsChangedHook) -> None:
    if fn not in _settings_changed:
        _settings_changed.append(fn)


def fire_settings_changed(
    section: str, actor_id: int | None, changes: dict[str, list[Any]]
) -> None:
    """Called by services inside the saving transaction, once per section that changed."""
    for fn in list(_settings_changed):
        fn(section, actor_id, changes)


# (new_values) -> None; raises ValidationFailed to refuse a Payments save (plan-022 R1-1).
PaymentsGuardHook = Callable[[dict[str, Any]], None]

_payments_guard: list[PaymentsGuardHook] = []


def register_payments_guard(fn: PaymentsGuardHook) -> None:
    if fn not in _payments_guard:
        _payments_guard.append(fn)


def fire_payments_guard(new_values: dict[str, Any]) -> None:
    """Called by `update_payments` under the settings lock, before the save."""
    for fn in list(_payments_guard):
        fn(new_values)


def registered_hooks() -> list[SettingsChangedHook]:
    """For tests: snapshot (copy) of the registry."""
    return list(_settings_changed)


def restore_hooks(saved: list[SettingsChangedHook]) -> None:
    """For tests."""
    _settings_changed[:] = saved
