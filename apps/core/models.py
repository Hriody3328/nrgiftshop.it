from django.db import models


class JobRun(models.Model):
    """One run of one registered task. Pruned after 14 days."""

    task = models.CharField(max_length=64)
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField()
    ok = models.BooleanField()
    detail = models.CharField(max_length=200, blank=True)  # no PII: counts / exception class

    class Meta:
        indexes = [models.Index(fields=["task", "-started_at"])]

    def __str__(self) -> str:
        return f"{self.task}#{self.pk}"


class WatchdogIncident(models.Model):
    """A task went stale. At most one open incident per task."""

    task = models.CharField(max_length=64)
    opened_at = models.DateTimeField()
    alerted_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["task"],
                condition=models.Q(closed_at__isnull=True),
                name="core_watchdog_one_open_incident_per_task",
            )
        ]

    def __str__(self) -> str:
        return f"{self.task}#{self.pk}"
