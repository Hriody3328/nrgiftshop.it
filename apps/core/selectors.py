from datetime import datetime

from django.db.models import Max
from django.utils import timezone

from . import tick_registry
from .models import JobRun


def last_ok_run_at(task: str) -> datetime | None:
    run = JobRun.objects.filter(task=task, ok=True).order_by("-started_at").first()
    return run.started_at if run else None


def last_run_at(task: str) -> datetime | None:
    run = JobRun.objects.filter(task=task).order_by("-started_at").first()
    return run.started_at if run else None


def stale_tasks(now: datetime | None = None) -> list[str]:
    """Names of registered tasks with no ok run within their `max_age` (never ran = stale).

    One aggregate query for all tasks.
    """
    now = now or timezone.now()
    last_ok = dict(
        JobRun.objects.filter(ok=True).values_list("task").annotate(last=Max("started_at"))
    )
    stale = []
    for task in tick_registry.all_tasks():
        last = last_ok.get(task.name)
        if last is None or now - last > task.max_age:
            stale.append(task.name)
    return sorted(stale)
