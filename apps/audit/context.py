"""Per-request audit context (who, from which IP), kept in a contextvar."""

import hashlib
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

from django.conf import settings
from django.http import HttpRequest


@dataclass(frozen=True)
class AuditContext:
    ip_hash: str
    # Evaluated when an entry is written, so a login inside the request is seen.
    actor_id: Callable[[], int | None]


_current: ContextVar[AuditContext | None] = ContextVar("audit_context", default=None)


def get_context() -> AuditContext | None:
    return _current.get()


def set_context(ctx: AuditContext | None) -> object:
    return _current.set(ctx)


def reset_context(token: object) -> None:
    _current.reset(token)  # type: ignore[arg-type]


def hash_ip(ip: str | None) -> str:
    """Salted hash: stable for the same IP, not reversible without the salt."""
    if not ip:
        return ""
    return hashlib.sha256(f"{settings.IP_HASH_SALT}:{ip}".encode()).hexdigest()


def client_ip_hash(request: HttpRequest) -> str:
    from allauth.core.internal.httpkit import get_client_ip

    return hash_ip(get_client_ip(request))
