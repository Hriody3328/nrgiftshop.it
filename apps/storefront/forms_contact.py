"""Contact form: field rules, honeypot and the signed time token (plan-003 S2, S3)."""

import time
from datetime import UTC, datetime

from django import forms
from django.core.signing import BadSignature, TimestampSigner
from django.utils.translation import gettext_lazy as _

from apps.content.services.contact import (
    MESSAGE_MAX,
    MESSAGE_MIN,
    NAME_MAX,
    PHONE_MAX,
    clean_line,
    clean_message,
)

SIGNER_SALT = "contact"
MIN_SECONDS = 3  # faster than this is a bot
MAX_SECONDS = 2 * 3600  # an older form is stale: ask the visitor to send it again


def make_token(now: float | None = None) -> str:
    # whole seconds: a version starting within the render's second is read as the previous one
    return TimestampSigner(salt=SIGNER_SALT).sign(str(int(now if now is not None else time.time())))


def _issued(token: str) -> int | None:
    """The issue time inside the token; None when it is missing or not ours."""
    try:
        return int(TimestampSigner(salt=SIGNER_SALT).unsign(token or ""))
    except (BadSignature, ValueError):
        return None


def token_issued_at(token: str) -> datetime | None:
    issued = _issued(token)
    return None if issued is None else datetime.fromtimestamp(issued, tz=UTC)


def token_age(token: str, now: float | None = None) -> float | None:
    """Seconds since the token was issued; None when it is missing or not ours."""
    issued = _issued(token)
    if issued is None:
        return None
    return (now if now is not None else time.time()) - issued


class ContactForm(forms.Form):
    name = forms.CharField(max_length=NAME_MAX, strip=False, label=_("Name"))
    email = forms.EmailField(max_length=254, label=_("Email"))
    phone = forms.CharField(max_length=PHONE_MAX, required=False, label=_("Phone (optional)"))
    message = forms.CharField(widget=forms.Textarea, label=_("Message"))
    privacy = forms.BooleanField(required=True, label=_("Privacy"))
    website = forms.CharField(required=False)  # honeypot
    ts = forms.CharField(required=False)

    def honeypot_filled(self) -> bool:
        """The hidden field a person never sees was filled in. Works on unvalidated data."""
        return bool((self.data.get("website") or "").strip())

    def too_fast(self) -> bool:
        """The form came back in under MIN_SECONDS. Checked only after the form is valid, so a
        person who presses Send on an empty form sees field errors, not a fake success."""
        age = token_age(self.data.get("ts", ""))
        return age is not None and age < MIN_SECONDS

    def reusable_token(self) -> str:
        """Token for a re-rendered form: keep the posted one while it is still good, so a quick
        resubmit after fixing an error is not read as a bot; else issue a new one."""
        posted = self.data.get("ts", "")
        age = token_age(posted)
        return posted if age is not None and 0 <= age <= MAX_SECONDS else make_token()

    def clean_name(self) -> str:
        raw = self.cleaned_data["name"]
        if "\r" in raw or "\n" in raw:
            raise forms.ValidationError(_("The name must be on one line."))
        name = clean_line(raw)
        if not name:
            raise forms.ValidationError(_("Enter your name."))
        return name

    def clean_phone(self) -> str:
        return clean_line(self.cleaned_data.get("phone", ""))

    def clean_message(self) -> str:
        text = clean_message(self.cleaned_data["message"])
        if len(text) < MESSAGE_MIN:
            raise forms.ValidationError(
                _("The message must have at least %(n)d characters."), params={"n": MESSAGE_MIN}
            )
        if len(text) > MESSAGE_MAX:
            raise forms.ValidationError(
                _("The message can have at most %(n)d characters."), params={"n": MESSAGE_MAX}
            )
        return text

    def clean_privacy(self) -> bool:
        if not self.cleaned_data.get("privacy"):
            raise forms.ValidationError(_("You must accept the privacy notice."))
        return True

    def clean(self) -> dict[str, object]:
        data = super().clean() or {}
        age = token_age(self.data.get("ts", ""))
        if age is None or age > MAX_SECONDS:
            raise forms.ValidationError(_("The form has expired. Please send it again."))
        return data
