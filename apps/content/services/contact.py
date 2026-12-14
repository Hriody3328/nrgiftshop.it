"""Contact form writes: save the message and queue the email to the shop in one transaction."""

import logging
import re

from django.conf import settings
from django.db import transaction

from apps.content import selectors
from apps.content.errors import ContactInvalid
from apps.content.models import ContactMessage
from apps.notify.services import notify
from apps.shop.selectors import get_settings

logger = logging.getLogger(__name__)

NAME_MAX, PHONE_MAX = 100, 20
MESSAGE_MIN, MESSAGE_MAX = 10, 2000
LANGUAGES = ("it", "en")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_CONTROL_KEEP_NEWLINE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]")


def clean_line(value: str) -> str:
    """One-line text: control characters removed, whitespace trimmed."""
    return _CONTROL.sub("", value or "").strip()


def clean_message(value: str) -> str:
    """Message text: control characters removed except newline and tab, CRLF -> LF."""
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL_KEEP_NEWLINE.sub("", text).strip()


def submit_contact_message(
    *,
    name: str,
    email: str,
    phone: str,
    message: str,
    language: str,
    ip_key: str,
    privacy_version: str,
) -> ContactMessage:
    """Save the message and queue one email per recipient. Atomic: no row without its email."""
    if "\n" in name or "\r" in name:
        raise ContactInvalid("name")
    name, phone, message = clean_line(name), clean_line(phone), clean_message(message)
    email = (email or "").strip().lower()
    if not name or len(name) > NAME_MAX or len(phone) > PHONE_MAX or not email:
        raise ContactInvalid("field")
    if not MESSAGE_MIN <= len(message) <= MESSAGE_MAX:
        raise ContactInvalid("message")
    if language not in LANGUAGES:
        raise ContactInvalid("language")
    with transaction.atomic():
        row = ContactMessage.objects.create(
            name=name,
            email=email,
            phone=phone,
            message=message,
            language=language,
            privacy_version=privacy_version,
            ip_key=ip_key,
        )
        _queue_email(row)
    logger.info("contact message saved", extra={"contact_message_id": row.pk})
    return row


def _queue_email(row: ContactMessage) -> None:
    shop_email = get_settings().email.strip()
    context = {
        "id": row.pk,
        "name": row.name,
        "email": row.email,
        "phone": row.phone,
        "message": row.message,
        "sent_at": row.created_at.isoformat(timespec="minutes"),
    }
    base = f"contact:{row.pk}"
    if shop_email:
        notify(
            template="contact_message",
            to_address=shop_email,
            context=context,
            language="it",
            dedupe_key=base,
        )
        return
    owners = list(selectors.active_owners())
    for owner in owners:
        notify(
            template="contact_message",
            user=owner,
            context=context,
            language="it",
            dedupe_key=f"{base}:u{owner.pk}",
        )
    if owners:
        return
    if settings.OWNER_ALERT_EMAIL:  # no shop email and no owner: the deploy alert address
        notify(template="contact_message", context=context, language="it", dedupe_key=base)
        return
    logger.warning("contact message #%s saved, but nobody is set up to be told", row.pk)
