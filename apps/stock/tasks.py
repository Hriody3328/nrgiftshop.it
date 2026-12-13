"""Scheduled stock jobs (registered in `StockConfig.ready()`): the daily low-stock digest and the
hourly consistency check. Both queue messages through `notify` (Telegram first, email fallback)
and rely on its dedupe keys, so overlapping ticks never send twice."""

from datetime import date, datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.core import tick_registry
from apps.notify.models import Channel, NotificationOutbox
from apps.notify.services import notify

from . import checks
from .selectors.alerts import LowRow, low_stock, low_stock_count

MAX_PROBLEM_LINES = 20
NAME_CHARS, LABEL_CHARS = 60, 40
TEXT_BUDGET = 3800  # Telegram refuses a message over 4,096 characters
ROW_OVERHEAD = 24  # "- ", " (", ")", " [", "]", ": 99999 / 99999" and the newline


def _one_line(text: str, limit: int) -> str:
    """One line, single spaces, cut: a name can never add lines, links or a long tail."""
    return " ".join((text or "").split())[:limit]


def _now() -> datetime:
    """Local (Rome) time; the single seam tests replace to fake the clock."""
    return timezone.localtime()


def _row_context(row: LowRow) -> dict[str, Any]:
    """Names and quantities only: this message also goes to staff, so no cost of any kind."""
    return {
        "name_it": _one_line(row.name_it, NAME_CHARS),
        "name_en": _one_line(row.name_en, NAME_CHARS),
        "label_it": _one_line(row.label_it, LABEL_CHARS),
        "label_en": _one_line(row.label_en, LABEL_CHARS),
        "sku": _one_line(row.sku, LABEL_CHARS),
        "available": row.available,
        "threshold": row.threshold,
    }


def _digest_context(today: date, rows: list[LowRow], total: int) -> dict[str, Any]:
    """At most STOCK_DIGEST_MAX_LINES rows and about TEXT_BUDGET characters; the rest is `more`."""
    out: list[dict[str, Any]] = []
    used = 0
    for row in rows[: settings.STOCK_DIGEST_MAX_LINES]:
        ctx = _row_context(row)
        size = ROW_OVERHEAD + max(
            len(ctx["name_it"]) + len(ctx["label_it"]), len(ctx["name_en"]) + len(ctx["label_en"])
        )
        size += len(ctx["sku"])
        if used + size > TEXT_BUDGET:
            break
        used += size
        out.append(ctx)
    return {"date": today.isoformat(), "rows": out, "more": max(total - len(out), 0)}


def low_stock_digest() -> str:
    """The first run at or after STOCK_DIGEST_HOUR (Rome) in which something is low sends one
    message per active portal user (owner and staff). One per user per day; a missed day is
    never backfilled (the key carries the day)."""
    now = _now()
    if now.hour < settings.STOCK_DIGEST_HOUR:
        return "too early"
    today = now.date()
    keys = {
        user_id: f"low-stock:{today.isoformat()}:{user_id}"
        for user_id in User.objects.filter(
            role__in=[Role.OWNER, Role.STAFF], is_active=True
        ).values_list("pk", flat=True)
    }
    done = set(
        NotificationOutbox.objects.filter(dedupe_key__in=keys.values()).values_list(
            "dedupe_key", flat=True
        )
    )
    todo = [uid for uid, key in keys.items() if key not in done]
    if not todo:
        return "already sent"
    rows = low_stock(settings.STOCK_DIGEST_MAX_LINES)  # a capped read, never every low row
    if not rows:
        return "nothing low"
    total = low_stock_count()
    context = _digest_context(today, rows, max(total, len(rows)))
    sent = 0
    with transaction.atomic():
        for user in User.objects.filter(pk__in=todo, is_active=True):
            queued = notify(
                template="low_stock_digest",
                channel=Channel.TELEGRAM,
                user=user,
                context=context,
                dedupe_key=keys[user.pk],
            )
            sent += queued is not None
    return f"queued {sent} of {total} low"


def stock_check() -> str:
    """Run every registered consistency check; alert the active owners (never staff) once per
    Rome day. Problem texts carry ids and quantities only."""
    problems = checks.run_checks()
    if not problems:
        return "ok"
    today = _now().date().isoformat()
    context = {
        "date": today,
        "problems": problems[:MAX_PROBLEM_LINES],
        "more": max(len(problems) - MAX_PROBLEM_LINES, 0),
    }
    with transaction.atomic():
        for owner in User.objects.filter(role=Role.OWNER, is_active=True):
            notify(
                template="stock_check",
                channel=Channel.TELEGRAM,
                user=owner,
                context=context,
                dedupe_key=f"stock-check:{today}:{owner.pk}",
            )
    return f"{len(problems)} problems"


def register_tasks() -> None:
    tick_registry.register(
        "stock_check",
        stock_check,
        every=timedelta(hours=1),
        max_age=timedelta(hours=3),
        timeout=timedelta(minutes=2),
    )
    tick_registry.register(
        "low_stock_digest",
        low_stock_digest,
        every=timedelta(minutes=5),
        max_age=timedelta(minutes=30),
        timeout=timedelta(minutes=2),
    )
