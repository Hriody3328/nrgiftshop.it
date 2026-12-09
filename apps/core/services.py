import logging
import time
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from integrations.mail import MailError, get_mail_client
from integrations.telegram import TelegramError, get_telegram_client

from . import selectors, tick_registry
from .models import JobRun, WatchdogIncident

logger = logging.getLogger(__name__)


# --- advisory lock ------------------------------------------------------
def try_tick_lock() -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [settings.TICK_LOCK_ID])
        return bool(cursor.fetchone()[0])


def release_tick_lock() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_unlock(%s)", [settings.TICK_LOCK_ID])


# --- tick ---------------------------------------------------------------
def run_task(task: tick_registry.Task) -> JobRun:
    """Run one task and write its own JobRun. Never raises."""
    started = timezone.now()
    t0 = time.monotonic()
    ok, detail = True, ""
    try:
        detail = task.func() or ""
        if time.monotonic() - t0 > task.timeout.total_seconds():
            ok, detail = False, "timeout exceeded"
    except Exception as exc:
        # Only the class name is stored; the traceback goes to the (email-redacted) log.
        logger.exception("task %s failed", task.name)
        ok, detail = False, type(exc).__name__
    return JobRun.objects.create(
        task=task.name, started_at=started, finished_at=timezone.now(), ok=ok, detail=detail[:200]
    )


def is_due(task: tick_registry.Task) -> bool:
    last = selectors.last_run_at(task.name)
    return last is None or timezone.now() - last >= task.every


def run_due_tasks() -> list[JobRun]:
    return [run_task(task) for task in tick_registry.all_tasks() if is_due(task)]


def prune_jobruns() -> str:
    cutoff = timezone.now() - timedelta(days=settings.JOBRUN_KEEP_DAYS)
    deleted, _ = JobRun.objects.filter(started_at__lt=cutoff).delete()
    return f"deleted {deleted}"


# --- watchdog (calls the adapters directly: it must work when the tick is dead) ---
def _alert(subject: str, text: str) -> bool:
    """Telegram + email to the owner. True if at least one channel succeeded.

    Telegram goes first so a stuck SMTP server cannot delay or block that alert.
    """
    delivered = False
    try:
        telegram = get_telegram_client()
        for chat_id in tick_registry.owner_chat_ids():
            try:
                telegram.send_message(chat_id, f"{subject}\n{text}")
                delivered = True
            except TelegramError:
                logger.warning("watchdog: telegram alert failed")
    except Exception:
        logger.exception("watchdog: telegram alert crashed")
    if settings.OWNER_ALERT_EMAIL:
        try:
            get_mail_client().send(to=settings.OWNER_ALERT_EMAIL, subject=subject, text=text)
            delivered = True
        except MailError:
            logger.warning("watchdog: mail alert failed")
        except Exception:
            logger.exception("watchdog: mail alert crashed")
    return delivered


def run_watchdog() -> dict[str, list[str]]:
    """One pass: open + alert incidents for stale tasks, close + announce recovered ones."""
    now = timezone.now()
    stale = set(selectors.stale_tasks(now))
    opened: list[str] = []
    recovered: list[str] = []

    for incident in WatchdogIncident.objects.filter(closed_at__isnull=True):
        if incident.task in stale:
            if incident.alerted_at is None and _alert(*_stale_message(incident.task)):
                incident.alerted_at = timezone.now()
                incident.save(update_fields=["alerted_at"])
            continue
        # Close first, then announce: a crash in between loses one message, never repeats it.
        updated = WatchdogIncident.objects.filter(pk=incident.pk, closed_at__isnull=True).update(
            closed_at=timezone.now()
        )
        if updated:
            _alert(
                f"[NR Gift Shop] Recovered: {incident.task}",
                f"Task '{incident.task}' is running again.",
            )
            recovered.append(incident.task)

    open_tasks = set(
        WatchdogIncident.objects.filter(closed_at__isnull=True).values_list("task", flat=True)
    )
    for name in sorted(stale - open_tasks):
        incident = WatchdogIncident.objects.create(task=name, opened_at=now)
        if _alert(*_stale_message(name)):
            incident.alerted_at = timezone.now()
            incident.save(update_fields=["alerted_at"])
        opened.append(name)
    return {"opened": opened, "recovered": recovered}


def _stale_message(task: str) -> tuple[str, str]:
    return (
        f"[NR Gift Shop] Task stale: {task}",
        f"Task '{task}' has not finished OK within its allowed time. Check the tick container.",
    )
