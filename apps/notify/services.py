import hashlib
import logging
import secrets
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.language import is_staff_role, language_of
from apps.accounts.models import Language, Role, User
from apps.core.privacy import ERASED_DOMAIN
from integrations.mail import MailError, get_mail_client
from integrations.telegram import TelegramError, Update, get_telegram_client

from . import selectors
from .models import Channel, NotificationOutbox, Status, TelegramLink, TelegramPollState
from .rendering import render_email, render_telegram

logger = logging.getLogger(__name__)


class LinkNotAllowedError(Exception):
    """Only owner and staff users may link Telegram."""


# --- write side: notify() ----------------------------------------------
def notify(
    *,
    template: str,
    channel: str = Channel.EMAIL,
    user: User | None = None,
    to_address: str = "",
    context: dict[str, Any] | None = None,
    language: str | None = None,
    dedupe_key: str | None = None,
) -> NotificationOutbox | None:
    """Queue one message inside the caller's transaction (rolled back = never sent).

    Telegram needs a user (ValueError otherwise); a user without a linked chat falls back to
    email at once (the user's address). With a
    `dedupe_key`, a second call returns the existing row instead of queuing a duplicate.
    A deactivated user gets nothing: no row, returns None (info log).
    """
    if user is not None and not user.is_active:
        logger.info("notify skipped: user#%s is inactive (template=%s)", user.pk, template)
        return None
    if channel == Channel.TELEGRAM:
        if user is None:
            raise ValueError("notify(channel=telegram) needs a user (a chat id is never passed in)")
        chat_id = selectors.active_chat_id(user.pk)
        if chat_id is None:
            channel = Channel.EMAIL  # nothing to send to on Telegram
            to_address = ""  # never reuse a caller-supplied value as an email address
        else:
            to_address = str(chat_id)
    if channel == Channel.EMAIL and not to_address:
        to_address = user.email if user else settings.OWNER_ALERT_EMAIL
    if not to_address:
        raise ValueError("notify() needs a recipient (user, to_address or OWNER_ALERT_EMAIL)")
    if channel == Channel.EMAIL and to_address.strip().lower().endswith(ERASED_DOMAIN):
        logger.info("notify skipped: erased address (template=%s)", template)  # R15
        return None
    row = NotificationOutbox(
        channel=channel,
        to_user=user,
        to_address=to_address,
        template=template,
        context=context or {},
        language=language or (language_of(user) if user else Language.IT),
        status=Status.PENDING,
        dedupe_key=dedupe_key,
        next_try_at=timezone.now(),
    )
    try:
        with (
            transaction.atomic()
        ):  # savepoint: a duplicate must not poison the caller's transaction
            row.save()
    except IntegrityError:
        if dedupe_key:
            return NotificationOutbox.objects.get(dedupe_key=dedupe_key)
        raise
    return row


def redact_sent(*, prefix: str, keys: tuple[str, ...], older_than: timedelta) -> int:
    """Drop `keys` from the context of rows in a final status (sent or failed) created more than
    `older_than` ago whose template starts with `prefix` (secrets such as a token link must not
    outlive the mail). Pending and sending rows are kept: they still have to be delivered.
    Returns the number of rows changed."""
    cutoff = timezone.now() - older_than
    rows = NotificationOutbox.objects.filter(
        status__in=[Status.SENT, Status.FAILED],
        created_at__lt=cutoff,
        template__startswith=prefix,
        context__has_any_keys=list(keys),
    )
    changed = 0
    for row in rows.iterator():
        context = {k: v for k, v in row.context.items() if k not in keys}
        NotificationOutbox.objects.filter(pk=row.pk).update(context=context)
        changed += 1
    return changed


# --- outbox sender ------------------------------------------------------
def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(60 * 2 ** (attempts - 1), 3600))


def claim_batch(limit: int | None = None) -> list[NotificationOutbox]:
    """Mark up to `limit` due rows as sending (SKIP LOCKED: senders never share a row)."""
    now = timezone.now()
    stale_before = now - timedelta(minutes=settings.OUTBOX_STALE_CLAIM_MINUTES)
    with transaction.atomic():
        rows = list(
            NotificationOutbox.objects.select_for_update(skip_locked=True)
            .filter(
                Q(status=Status.PENDING, next_try_at__lte=now)
                | Q(status=Status.SENDING, locked_at__lt=stale_before)
            )
            .order_by("next_try_at", "id")[: limit or settings.OUTBOX_BATCH_SIZE]
        )
        for row in rows:
            row.status = Status.SENDING
            row.locked_at = now
            row.attempts += 1
            row.save(update_fields=["status", "locked_at", "attempts"])
    return rows


def _to_staff(row: NotificationOutbox) -> bool:
    """The owner, a staff member or the shop's alert address; everybody else is a customer."""
    if row.to_user is not None:
        return is_staff_role(row.to_user)
    return row.to_address == settings.OWNER_ALERT_EMAIL


def _deliver(row: NotificationOutbox) -> None:
    if row.channel == Channel.EMAIL:
        mail = render_email(row.template, row.context, row.language, staff=_to_staff(row))
        get_mail_client().send(
            to=row.to_address, subject=mail.subject, text=mail.text, html=mail.html
        )
    else:
        text = render_telegram(row.template, row.context, row.language)
        get_telegram_client().send_message(row.to_address, text)


def _mark_failed_attempt(row: NotificationOutbox, error: Exception) -> None:
    row.last_error = type(error).__name__
    row.locked_at = None
    if row.attempts >= settings.OUTBOX_MAX_ATTEMPTS:
        row.status = Status.FAILED
        with transaction.atomic():  # FAILED and its email fallback land together or not at all
            row.save(update_fields=["status", "last_error", "locked_at"])
            if row.channel == Channel.TELEGRAM:
                _queue_email_fallback(row)
        logger.error("outbox %s failed for good after %s attempts", row.pk, row.attempts)
        return
    row.status = Status.PENDING
    row.next_try_at = timezone.now() + _backoff(row.attempts)
    row.save(update_fields=["status", "last_error", "locked_at", "next_try_at"])


def _queue_email_fallback(row: NotificationOutbox) -> None:
    """One email row (dedupe key makes it exactly one) to the user, else to the owner."""
    if _recipient_inactive(row):
        logger.info("outbox %s: no fallback, the user is deactivated", row.pk)
        return
    address = row.to_user.email if row.to_user else settings.OWNER_ALERT_EMAIL
    if not address:
        logger.warning("outbox %s: no email address for the fallback", row.pk)
        return
    try:
        with transaction.atomic():
            NotificationOutbox.objects.create(
                channel=Channel.EMAIL,
                to_user=row.to_user,
                to_address=address,
                template=row.template,
                context=row.context,
                language=row.language,
                dedupe_key=f"fallback:{row.pk}",
                next_try_at=timezone.now(),
                fallback_of=row,
            )
    except IntegrityError:
        pass  # already queued


def _recipient_inactive(row: NotificationOutbox) -> bool:
    """True when the row targets a user that is deactivated now (fresh read, not row.to_user)."""
    return bool(row.to_user_id and User.objects.filter(pk=row.to_user_id, is_active=False).exists())


def send_one(row: NotificationOutbox) -> bool:
    if _recipient_inactive(row):  # claimed before the deactivation: drop it, send nothing
        row.status = Status.FAILED
        row.last_error = "UserDeactivated"
        row.locked_at = None
        row.save(update_fields=["status", "last_error", "locked_at"])
        return False
    try:
        _deliver(row)
    except (MailError, TelegramError) as exc:
        _mark_failed_attempt(row, exc)
        return False
    except Exception as exc:  # a broken template must not stop the batch
        logger.exception("outbox %s: delivery crashed", row.pk)
        _mark_failed_attempt(row, exc)
        return False
    row.status = Status.SENT
    row.sent_at = timezone.now()
    row.locked_at = None
    row.save(update_fields=["status", "sent_at", "locked_at"])
    return True


def send_outbox(limit: int | None = None) -> int:
    """Send one batch; returns the number sent."""
    return sum(send_one(row) for row in claim_batch(limit))


# --- Telegram link ------------------------------------------------------
def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def create_link_code(user: User) -> str:
    """One-time code (stored hashed, 10 min). Only owner / staff may link."""
    if user.role not in (Role.OWNER, Role.STAFF) or not user.is_active:
        raise LinkNotAllowedError
    code = secrets.token_urlsafe(24)
    expires = timezone.now() + timedelta(minutes=settings.TELEGRAM_LINK_TTL_MINUTES)
    TelegramLink.objects.update_or_create(
        user=user, defaults={"link_code_hash": _hash_code(code), "link_code_expires_at": expires}
    )
    return code


def deep_link(code: str) -> str:
    return f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}?start={code}"


@transaction.atomic
def complete_link(code: str, chat_id: int) -> TelegramLink | None:
    """Bind `chat_id` to the user that issued `code`. Expired / used / unknown code -> None."""
    if not code:
        return None
    link = (
        TelegramLink.objects.select_for_update()
        .select_related("user")
        .filter(link_code_hash=_hash_code(code), link_code_expires_at__gt=timezone.now())
        .first()
    )
    if link is None or link.user.role not in (Role.OWNER, Role.STAFF) or not link.user.is_active:
        return None
    # The same chat can belong to one user only: release it from any older link.
    TelegramLink.objects.filter(chat_id=chat_id).exclude(pk=link.pk).update(
        chat_id=None, active=False
    )
    link.chat_id = chat_id
    link.linked_at = timezone.now()
    link.active = True
    link.link_code_hash = ""  # one-time
    link.link_code_expires_at = None
    link.save()
    return link


def unlink(user: User) -> None:
    unlink_user_id(user.pk)


def unlink_user_id(user_id: int) -> None:
    TelegramLink.objects.filter(user_id=user_id).update(
        chat_id=None, active=False, link_code_hash="", link_code_expires_at=None, linked_at=None
    )


def on_user_deactivated(user_id: int) -> None:
    """The `accounts.hooks` user-deactivated hook: remove the Telegram link and cancel the
    user's queued messages (marked failed, reason `UserDeactivated`)."""
    NotificationOutbox.objects.filter(
        to_user_id=user_id, status__in=[Status.PENDING, Status.SENDING]
    ).update(status=Status.FAILED, last_error="UserDeactivated", locked_at=None)
    unlink_user_id(user_id)


def _handle_update(update: Update) -> bool:
    """Process one bot update; True when it linked a chat."""
    parts = update.text.split()
    if len(parts) == 2 and parts[0].split("@")[0] == "/start":
        link = complete_link(parts[1], update.chat_id)
        if link is not None:
            notify(
                template="telegram_linked",
                channel=Channel.TELEGRAM,
                user=link.user,
                dedupe_key=f"telegram-linked:{link.pk}:{update.update_id}",
            )
            return True
    return False


def poll_telegram() -> str:
    """Read new bot updates; `/start <code>` from a valid code links that chat. Others ignored.

    Each update runs in its own savepoint: one bad update is logged and skipped, and the
    offset always advances so it is never fetched again.
    """
    client = get_telegram_client()
    with transaction.atomic():
        state, _ = TelegramPollState.objects.select_for_update().get_or_create(pk=1)
        updates = client.get_updates(state.next_offset or None)
        linked = 0
        for update in updates:
            try:
                with transaction.atomic():
                    linked += _handle_update(update)
            except Exception:
                logger.exception("telegram update %s failed", update.update_id)
        if updates:
            state.next_offset = max(u.update_id for u in updates) + 1
            state.save(update_fields=["next_offset"])
    return f"updates={len(updates)} linked={linked}"
