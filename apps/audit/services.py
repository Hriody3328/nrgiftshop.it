from typing import Any

from django.db import models

from .context import get_context
from .models import ActivityLog

_UNSET: Any = object()


def log_activity(
    action: str,
    *,
    actor: models.Model | None = _UNSET,
    obj: models.Model | None = None,
    object_type: str = "",
    object_id: str | int = "",
    data: dict[str, Any] | None = None,
    ip_hash: str | None = None,
) -> ActivityLog:
    """Append one entry. `data` must not hold PII (use ids, never email / phone / address).

    Without `actor` the request's user is used (see AuditContextMiddleware); pass
    `actor=None` to force "system". Written inside the caller's transaction.
    """
    ctx = get_context()
    actor_id: int | None
    if actor is _UNSET:
        actor_id = ctx.actor_id() if ctx else None
    else:
        actor_id = actor.pk if actor is not None else None
    if obj is not None:
        object_type = object_type or obj._meta.label_lower
        object_id = object_id or str(obj.pk)
    if ip_hash is None:
        ip_hash = ctx.ip_hash if ctx else ""
    return ActivityLog.objects.create(
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=str(object_id),
        data=data or {},
        ip_hash=ip_hash,
    )
