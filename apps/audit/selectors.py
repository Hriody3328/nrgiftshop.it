from django.db.models import QuerySet

from .models import ActivityLog


def recent_activity(
    *, action: str | None = None, actor_id: int | None = None, limit: int = 100
) -> QuerySet[ActivityLog]:
    qs = ActivityLog.objects.all()
    if action:
        qs = qs.filter(action=action)
    if actor_id is not None:
        qs = qs.filter(actor_id=actor_id)
    return qs[:limit]


def for_object(object_type: str, object_id: str | int) -> QuerySet[ActivityLog]:
    return ActivityLog.objects.filter(object_type=object_type, object_id=str(object_id))
