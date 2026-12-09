"""Render notification templates: templates/notify/<template>/{email.html,email.txt,
email_subject.txt,telegram.txt}. Every template ships both channels (fallback needs email)."""

from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.template.loader import render_to_string
from django.utils import translation


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    text: str
    html: str


def _context(context: dict[str, Any]) -> dict[str, Any]:
    return {
        **context,
        "SITE_URL": settings.SITE_URL,
        "LANGUAGE_CODE": translation.get_language() or settings.LANGUAGE_CODE,
    }


def render_email(template: str, context: dict[str, Any], language: str) -> RenderedEmail:
    with translation.override(language):
        ctx = _context(context)
        base = f"notify/{template}"
        subject = render_to_string(f"{base}/email_subject.txt", ctx).strip()
        subject = " ".join(subject.split())  # a header must be one line
        return RenderedEmail(
            subject=subject,
            text=render_to_string(f"{base}/email.txt", ctx),
            html=render_to_string(f"{base}/email.html", ctx),
        )


def render_telegram(template: str, context: dict[str, Any], language: str) -> str:
    with translation.override(language):
        return render_to_string(f"notify/{template}/telegram.txt", _context(context)).strip()
