"""Plug-in points: accounts imports no higher app. notify registers its unlink in `ready()`."""

from collections.abc import Callable

# (user_id) -> None. Called inside the deactivating transaction.
UserDeactivatedHook = Callable[[int], None]

_user_deactivated: list[UserDeactivatedHook] = []


def register_user_deactivated(fn: UserDeactivatedHook) -> None:
    """Idempotent: registering the same function twice keeps one entry."""
    if fn not in _user_deactivated:
        _user_deactivated.append(fn)


def fire_user_deactivated(user_id: int) -> None:
    for fn in list(_user_deactivated):
        fn(user_id)


def registered_hooks() -> list[UserDeactivatedHook]:
    """For tests: snapshot (copy) of the registry."""
    return list(_user_deactivated)


def restore_hooks(saved: list[UserDeactivatedHook]) -> None:
    """For tests: put a snapshot back (never empty the registry for good)."""
    _user_deactivated[:] = saved
