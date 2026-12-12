"""Open / closed registry of stock consistency checks (plan-005 adds the reservation check).

Each check is one function returning human-readable problems ([] = clean). The scheduled job
(Build B) calls `run_checks()` and alerts the owners.
"""

from collections.abc import Callable

Check = Callable[[], list[str]]

_checks: list[Check] = []


def register_check(fn: Check) -> None:
    if fn not in _checks:
        _checks.append(fn)


def run_checks() -> list[str]:
    problems: list[str] = []
    for fn in list(_checks):
        problems.extend(fn())
    return problems


def registered_checks() -> list[Check]:
    """For tests: snapshot (copy) of the registry."""
    return list(_checks)


def restore_checks(saved: list[Check]) -> None:
    """For tests."""
    _checks[:] = saved
