"""The date range of a data report (plan-029): the quick ranges, or two dates of one's own."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from django import forms
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

_DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y"]
DEFAULT = "month"
QUICK = (
    ("today", gettext_lazy("Today")),
    ("7d", gettext_lazy("7 days")),
    ("month", gettext_lazy("This month")),
    ("all", gettext_lazy("All dates")),
)
_FIELD = forms.DateField(required=False, input_formats=_DATE_FORMATS)


@dataclass(frozen=True)
class DateRange:
    date_from: date | None
    date_to: date | None
    key: str  # a quick range, "" for own dates
    errors: list[str] = field(default_factory=list)

    @property
    def params(self) -> dict[str, str]:
        """The range as query parameters (a dropped date is not carried on)."""
        if self.key:
            return {"range": "" if self.key == DEFAULT else self.key}
        return {
            "from": self.date_from.isoformat() if self.date_from else "",
            "to": self.date_to.isoformat() if self.date_to else "",
        }

    @property
    def label(self) -> str:
        a = self.date_from.strftime("%d/%m/%Y") if self.date_from else ""
        b = self.date_to.strftime("%d/%m/%Y") if self.date_to else ""
        if a and a == b:
            return a
        if a and b:
            return _("From %(a)s to %(b)s") % {"a": a, "b": b}
        if a:
            return _("From %(a)s") % {"a": a}
        if b:
            return _("Up to %(b)s") % {"b": b}
        return _("All dates")


def quick_range(key: str, today: date) -> DateRange:
    start = {"today": today, "7d": today - timedelta(days=6), "all": None}.get(
        key, today.replace(day=1)
    )
    return DateRange(start, None if key == "all" else today, key)


def read_range(query: Any) -> DateRange:
    """`from` / `to` win over `range`. A date that cannot be used gives the default range and a
    message. Two empty date fields that were sent mean "all dates"."""
    today = timezone.localdate()
    keys = {key for key, _label in QUICK}
    raw_from = (query.get("from") or "").strip()
    raw_to = (query.get("to") or "").strip()
    if not raw_from and not raw_to:
        key = query.get("range", "")
        if key not in keys:
            key = "all" if "from" in query and "to" in query else DEFAULT
        return quick_range(key, today)
    fallback = quick_range(DEFAULT, today)
    try:
        start, end = _FIELD.clean(raw_from), _FIELD.clean(raw_to)
    except forms.ValidationError as exc:
        return DateRange(fallback.date_from, fallback.date_to, fallback.key, list(exc.messages))
    message = ""
    if any(d and not 2000 <= d.year <= 2100 for d in (start, end)):
        message = _("Enter a valid date.")
    elif start and end and start > end:
        message = _("The end date is before the start date.")
    if message:
        return DateRange(fallback.date_from, fallback.date_to, fallback.key, [message])
    for key, _label in QUICK:  # the form sends the dates of a quick range back: it stays that range
        quick = quick_range(key, today)
        if (quick.date_from, quick.date_to) == (start, end):
            return quick
    return DateRange(start, end, "")
