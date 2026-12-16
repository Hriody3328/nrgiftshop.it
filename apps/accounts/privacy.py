"""Registry of privacy sections (plan-007 §2.17). accounts imports no upper app: every app
registers its own section in `AppConfig.ready()`, the same pattern as `hooks.py` (D0008).

A section knows how to lock, check, export and erase the personal data one app holds."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class Subject:
    """Whose data it is: the account, plus its lower-case verified email (guest orders and
    contact messages are matched by email; empty when the account has no verified email)."""

    user_id: int
    emails: frozenset[str]
    # The account's own current email (lower case), read before erasure replaces it. Only the
    # notify section matches on it; guest orders are still matched by the verified `emails`.
    account_email: str = ""
    # Filled by the first section that knows (orders, at lock time, under the order locks) so
    # later sections do not re-query after an earlier `erase()` rewrote the matching columns.
    captured: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)


class PrivacySection(Protocol):
    key: str  # "orders", "payments", "catalogue", "content", "notify", "accounts"
    rank: int  # lock + erase order, low first; accounts = 90 (last)

    def lock(self, s: Subject) -> None: ...

    def blockers(self, s: Subject) -> list[str]: ...  # codes, read-only

    def export(self, s: Subject) -> dict[str, Any]: ...

    def erase(self, s: Subject) -> dict[str, int]: ...  # row counts, no PII


_sections: list[PrivacySection] = []


def register_section(section: PrivacySection) -> None:
    """Add a section. Registering the very same object again is a no-op; another section with
    the same key or rank raises ValueError."""
    for known in _sections:
        if known is section:
            return
        if known.key == section.key:
            raise ValueError(f"Privacy section key already registered: {section.key}")
        if known.rank == section.rank:
            raise ValueError(f"Privacy section rank already registered: {section.rank}")
    _sections.append(section)


def sections() -> list[PrivacySection]:
    """All sections, lowest rank first (a copy)."""
    return sorted(_sections, key=lambda s: s.rank)


def registered_sections() -> list[PrivacySection]:
    """For tests: snapshot (copy) of the registry."""
    return list(_sections)


def restore_sections(saved: list[PrivacySection]) -> None:
    """For tests: put a snapshot back."""
    _sections[:] = saved


def iso(value: datetime | None) -> str | None:
    """JSON-friendly datetime for the export."""
    return value.isoformat() if value is not None else None
