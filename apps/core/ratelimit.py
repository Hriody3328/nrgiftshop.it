"""Fixed-window rate limiter on one atomic statement (plan-005 V19).

`DatabaseCache.incr` is not atomic and culls keys when the table is full, so it is not used.
Each hit is `INSERT ... ON CONFLICT DO UPDATE ... RETURNING count`: concurrent hits never lose a
count. The caller passes the key it computed (an IP key, a session hash, an order id): core does
not import `audit`.

Call it from the view **before** the service transaction: a hit made inside an atomic block would
roll back with it, so the limiter refuses to run there.
"""

import hashlib
import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.db import connection
from django.utils import timezone

PRUNE_AFTER = timedelta(days=2)

_HIT_SQL = """
INSERT INTO core_ratebucket ("key", window_start, count) VALUES (%s, %s, 1)
ON CONFLICT ("key", window_start) DO UPDATE SET count = core_ratebucket.count + 1
RETURNING count
"""


@dataclass(frozen=True)
class Scope:
    """One counter to hit: a name, the caller's key, and the limit per window."""

    scope: str
    key: str
    limit: int
    window_seconds: int


@dataclass(frozen=True)
class Result:
    allowed: bool
    count: int  # hits in the current window, including this one
    limit: int
    retry_after: int  # seconds until the window ends (0 when allowed)

    def __bool__(self) -> bool:
        return self.allowed


def _bucket_key(scope: str, key: str) -> str:
    return hashlib.sha256(f"{scope}\x1f{key}".encode()).hexdigest()


def _window(now: datetime, window_seconds: int) -> tuple[datetime, int]:
    """(start of the current window, seconds left in it). Windows align to the Unix epoch."""
    epoch = int(now.timestamp())
    start = epoch - epoch % window_seconds
    return datetime.fromtimestamp(start, tz=UTC), start + window_seconds - epoch


def hit(scope: str, key: str, *, limit: int, window_seconds: int) -> Result:
    """Count one hit; `allowed` is False once the window holds more than `limit` hits."""
    if limit < 1 or window_seconds < 1:
        raise ValueError("limit and window_seconds must be at least 1")
    if connection.in_atomic_block:
        raise RuntimeError("rate limiter must run outside a transaction")
    start, left = _window(timezone.now(), window_seconds)
    with connection.cursor() as cursor:
        cursor.execute(_HIT_SQL, [_bucket_key(scope, key), start])
        count = int(cursor.fetchone()[0])
    allowed = count <= limit
    return Result(allowed, count, limit, 0 if allowed else max(left, 1))


def check_all(scopes: Iterable[Scope]) -> Result:
    """Hit every scope (so all counters stay in step) and return the worst result: the first
    refused one, else the allowed one closest to its limit."""
    results = [hit(s.scope, s.key, limit=s.limit, window_seconds=s.window_seconds) for s in scopes]
    if not results:
        return Result(True, 0, 0, 0)
    refused = [r for r in results if not r.allowed]
    if refused:
        return max(refused, key=lambda r: r.retry_after)
    return max(results, key=lambda r: r.count / r.limit if r.limit else math.inf)


def prune() -> str:
    """Delete counters whose window ended more than 2 days ago (registered as a tick task)."""
    from .models import RateBucket

    deleted, _ = RateBucket.objects.filter(window_start__lt=timezone.now() - PRUNE_AFTER).delete()
    return f"deleted {deleted}"
