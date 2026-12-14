"""Per-request audit context (who, from which IP), kept in a contextvar."""

import hashlib
import ipaddress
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


def ip_key(ip: str | None) -> str:
    """THE key of a client for order limits and IP rate-limit scopes (V18, V19): the whole
    address for IPv4, the /64 network for IPv6 (one household or attacker owns a whole /64), then
    salted like `hash_ip`. An IPv4-mapped IPv6 address counts as its IPv4 address. Build B passes
    this value as `placed_ip_key` and to `core.ratelimit`. An unparseable value gives ''."""
    if not ip:
        return ""
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return ""
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return hash_ip(str(addr.ipv4_mapped))
        return hash_ip(str(ipaddress.ip_network(f"{addr}/64", strict=False)))
    return hash_ip(str(addr))


def client_ip_hash(request: HttpRequest) -> str:
    from allauth.core.internal.httpkit import get_client_ip

    return hash_ip(get_client_ip(request))
