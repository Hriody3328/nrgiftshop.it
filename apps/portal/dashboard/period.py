"""What the charts of Home are asked for: the period, what it is compared with, and the channel."""

import calendar
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode

from django import forms
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.orders.insight_selectors import Window

DEFAULT = "30d"
PRESETS = (
    ("7d", gettext_lazy("7 days")),
    ("30d", gettext_lazy("30 days")),
    ("month", gettext_lazy("This month")),
    ("90d", gettext_lazy("90 days")),
    ("12m", gettext_lazy("12 months")),
)
CHANNELS = (
    ("", gettext_lazy("All")),
    ("online", gettext_lazy("Online")),
    ("store", gettext_lazy("Counter")),
)
DAILY_UP_TO = 92  # days; a longer period is drawn per month
MAX_DAYS = 366 * 5
_FIELD = forms.DateField(required=False, input_formats=["%Y-%m-%d", "%d/%m/%Y"])


@dataclass(frozen=True)
class Period:
    """Days are inclusive. `before` is the period it is compared with."""

    key: str  # a preset, "" for own dates
    first: date
    last: date
    before_first: date
    before_last: date
    channel: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def unit(self) -> str:
        return "day" if (self.last - self.first).days < DAILY_UP_TO else "month"

    @property
    def window(self) -> Window:
        return _window(self.first, self.last, self.channel)

    @property
    def before(self) -> Window:
        """Ends at the same time of day when the period ends today: a day that is not over is
        never set against a full one."""
        whole = _window(self.before_first, self.before_last, self.channel)
        if not self.open_today:
            return whole
        now = timezone.localtime().time().replace(tzinfo=None)
        end = timezone.make_aware(datetime.combine(self.before_last, now))
        return Window(whole.start, max(whole.start, end), self.channel)

    @property
    def open_today(self) -> bool:
        return self.last == timezone.localdate()

    @property
    def params(self) -> dict[str, str]:
        out = {"from": self.first.isoformat(), "to": self.last.isoformat()}
        if self.key:
            out = {} if self.key == DEFAULT else {"range": self.key}
        return out | ({"ch": self.channel} if self.channel else {})

    def buckets(self) -> list[date]:
        return _buckets(self.first, self.last, self.unit)

    def before_buckets(self) -> list[date]:
        """The buckets drawn behind `buckets()`, one for one; [] when months do not line up."""
        if self.unit == "month" and not self.key:
            return []
        return _buckets(self.before_first, self.before_last, self.unit)

    @property
    def label(self) -> str:
        a, b = self.first.strftime("%d/%m/%Y"), self.last.strftime("%d/%m/%Y")
        return a if a == b else _("From %(a)s to %(b)s") % {"a": a, "b": b}

    @property
    def before_label(self) -> str:
        a, b = (d.strftime("%d/%m/%Y") for d in (self.before_first, self.before_last))
        return a if a == b else f"{a} - {b}"


def _window(first: date, last: date, channel: str) -> Window:
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(first, time.min), tz)
    end = timezone.make_aware(datetime.combine(last + timedelta(days=1), time.min), tz)
    return Window(start, end, channel)


def _buckets(first: date, last: date, unit: str) -> list[date]:
    if unit == "day":
        return [first + timedelta(days=n) for n in range((last - first).days + 1)]
    out, month = [], first.replace(day=1)
    while month <= last:
        out.append(month)
        month = (month + timedelta(days=32)).replace(day=1)
    return out


def _on_day(year: int, month: int, day: int) -> date:
    """That day, or the last day of a shorter month."""
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def preset(key: str, today: date, channel: str = "", errors: list[str] | None = None) -> Period:
    errors = errors or []
    if key == "month":
        first = today.replace(day=1)
        end = first - timedelta(days=1)
        last = _on_day(end.year, end.month, today.day)
        return Period(key, first, today, end.replace(day=1), last, channel, errors)
    if key == "12m":
        first = date(today.year - 1, today.month, 1)
        first = (first + timedelta(days=32)).replace(day=1)
        return Period(
            key,
            first,
            today,
            first.replace(year=first.year - 1),
            _on_day(today.year - 1, today.month, today.day),
            channel,
            errors,
        )
    days = {"7d": 7, "90d": 90}.get(key, 30)
    return _same_length(
        key if key in ("7d", "90d") else DEFAULT,
        today - timedelta(days=days - 1),
        today,
        channel,
        errors,
    )


def _same_length(key: str, first: date, last: date, channel: str, errors: list[str]) -> Period:
    length = last - first
    before_last = first - timedelta(days=1)
    return Period(key, first, last, before_last - length, before_last, channel, errors)


def read_period(query: Any) -> Period:
    """`from` / `to` win over `range`. Dates that cannot be used give the default and a message."""
    today = timezone.localdate()
    channel = query.get("ch", "")
    channel = channel if channel in ("online", "store") else ""
    raw_from, raw_to = ((query.get(name) or "").strip() for name in ("from", "to"))
    if not raw_from and not raw_to:
        return preset(query.get("range", ""), today, channel)
    message = ""
    try:
        first, last = _FIELD.clean(raw_from), _FIELD.clean(raw_to) or today
    except forms.ValidationError as exc:
        return preset(DEFAULT, today, channel, list(exc.messages))
    if first is None:
        message = _("Choose the first day too.")
    elif not (2000 <= first.year <= 2100 and 2000 <= last.year <= 2100):
        message = _("Enter a valid date.")
    elif first > min(last, today):
        message = _("The end date is before the start date.")
        if first > today:
            message = _("The first day is in the future.")
    elif (last - first).days >= MAX_DAYS:
        message = _("Choose at most 5 years.")
    if message or first is None:
        return preset(DEFAULT, today, channel, [message])
    last = min(last, today)
    for key, _label in PRESETS:
        quick = preset(key, today, channel)
        if (quick.first, quick.last) == (first, last):
            return quick
    return _same_length("", first, last, channel, [])


def query_of(params: dict[str, str]) -> str:
    return f"?{urlencode(params)}" if params else ""
