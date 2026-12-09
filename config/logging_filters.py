"""Logging helpers: keep personal data (email addresses) out of log lines and error reports."""

import logging
import re
from typing import Any

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def redact_emails(text: str) -> str:
    return _EMAIL_RE.sub("[email]", text) if "@" in text else text


class EmailRedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if "@" in message:
            record.msg = redact_emails(message)
            record.args = None
        if record.exc_info:
            # Format the traceback now, redact it, and drop exc_info so handlers reuse exc_text.
            if not record.exc_text:
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            record.exc_info = None
        if record.exc_text:
            record.exc_text = redact_emails(record.exc_text)
        return True


def sentry_before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any]:
    """Redact email addresses in the message and exception values of a Sentry event."""
    if isinstance(event.get("message"), str):
        event["message"] = redact_emails(event["message"])
    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        for key in ("message", "formatted"):
            if isinstance(logentry.get(key), str):
                logentry[key] = redact_emails(logentry[key])
    for exc in (event.get("exception") or {}).get("values", []):
        if isinstance(exc.get("value"), str):
            exc["value"] = redact_emails(exc["value"])
    return event
