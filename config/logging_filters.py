"""Logging helpers: keep personal data (email addresses) out of log lines and error reports."""

import logging
import re
from typing import Any

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Order access (`?t=`) and pay (`?p=`) tokens, wherever a URL shows up in a text.
_TOKEN_RE = re.compile(r"([?&](?:t|p)=)[^&#\s'\"<>]+")
_MAX_DEPTH = 30

# sentry-sdk 3.x: `send_default_pii` is gone (an unknown option is a TypeError at start-up).
# Collect nothing personal or secret: order pages carry tokens in the query string, PayPal code
# holds OAuth headers in local variables, webhook code holds payer data.
SENTRY_DATA_COLLECTION: dict[str, Any] = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "off"}},
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "stack_frame_variables": False,
}


def redact_emails(text: str) -> str:
    return _EMAIL_RE.sub("[email]", text) if "@" in text else text


def _clean_text(text: str) -> str:
    text = redact_emails(text)
    return _TOKEN_RE.sub(r"\1[Filtered]", text) if "=" in text else text


def _scrub(value: Any, depth: int = 0) -> Any:
    """Every string of a Sentry event, at any depth: emails and tokens out."""
    if depth > _MAX_DEPTH:
        return value
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, dict):
        return {key: _scrub(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item, depth + 1) for item in value]
    return value


def _strip_query(url: str) -> str:
    return url.split("?", 1)[0].split("#", 1)[0]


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
    """Drop the query string (pay / access tokens) from the request and the breadcrumbs, then
    redact emails and `?t=` / `?p=` tokens in every string of the event (messages, exception
    values, frame data, extra), whatever `SENTRY_DATA_COLLECTION` already left out."""
    request = event.get("request")
    if isinstance(request, dict):
        if "query_string" in request:
            request["query_string"] = ""
        if isinstance(request.get("url"), str):
            request["url"] = _strip_query(request["url"])
    crumbs = event.get("breadcrumbs")
    crumb_list = crumbs.get("values", []) if isinstance(crumbs, dict) else crumbs
    for crumb in crumb_list if isinstance(crumb_list, list) else []:
        data = crumb.get("data") if isinstance(crumb, dict) else None
        if isinstance(data, dict):
            if isinstance(data.get("url"), str):
                data["url"] = _strip_query(data["url"])
            for key in ("http.query", "query_string"):
                if key in data:
                    data[key] = ""
    cleaned: dict[str, Any] = _scrub(event)
    return cleaned
