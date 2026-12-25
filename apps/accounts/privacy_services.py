"""GDPR export and erasure (plan-007 §2.17, F18, F19). Erasure = anonymise: orders, payments and
events are legal records, so money rows are never touched. The sections (one per app) do the
work; this module orders them, locks, checks the blockers and sends the confirmation mail."""

import logging
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation

from apps.audit.services import log_activity

from . import hooks, privacy, selectors
from .models import Role, User

logger = logging.getLogger(__name__)

# no erasure until this long after the last delivery (return window); the orders section waits
# longer when the shop's `return_window_days` is longer
ERASURE_WAIT_DAYS = 30
ERASURE_PAYPAL_HOLD_DAYS = 180  # PayPal dispute / chargeback window (Q7)
EXPORT_FORMAT = "nrgiftshop-personal-data/1"

BLOCKER_CODES: tuple[str, ...] = (
    "open_order",
    "under_review",
    "return_window",
    "open_return",
    "payment_in_flight",
    "money_held",
    "money_due",
    "paypal_claim_window",
    "payment_unresolved",
    "refund_in_flight",
    "webhook_pending",
    "label_open",
)


class PrivacyError(Exception):
    """Base of the privacy errors. `status` is the HTTP code a view should answer."""

    status = 400


class NotCustomerError(PrivacyError):
    """Only a customer account can be exported or erased here."""

    status = 403


class AlreadyErasedError(PrivacyError):
    """The account was erased already (a second request, or a race)."""

    status = 409


@dataclass(frozen=True)
class ErasureResult:
    done: bool
    blockers: tuple[str, ...] = ()
    counts: dict[str, int] = field(default_factory=dict)


def _subject(user: User) -> privacy.Subject:
    email = selectors.verified_login_email(user)
    return privacy.Subject(
        user_id=user.pk,
        emails=frozenset({email}) if email else frozenset(),
        account_email=(user.email or "").strip().lower(),
    )


def _check_customer(user: User) -> None:
    if user.role != Role.CUSTOMER:
        raise NotCustomerError("Not a customer account.")
    if user.erased_at is not None:
        raise AlreadyErasedError("Account already erased.")


def _ordered(codes: set[str]) -> list[str]:
    return [c for c in BLOCKER_CODES if c in codes]


def erasure_blockers(user: User) -> list[str]:
    """Read-only preview: why erasure would be refused now (codes in BLOCKER_CODES order)."""
    _check_customer(user)
    subject = _subject(user)
    found: set[str] = set()
    for section in privacy.sections():
        found.update(section.blockers(subject))
    return _ordered(found)


def export_personal_data(user: User) -> dict[str, Any]:
    """Everything the shop holds about this customer, JSON-serialisable (Decimals as strings,
    datetimes ISO). No secrets: hashes, tokens, PayPal ids and staff notes are left out."""
    _check_customer(user)
    subject = _subject(user)
    data: dict[str, Any] = {
        "format": EXPORT_FORMAT,
        "generated_at": timezone.now().isoformat(),
    }
    for section in privacy.sections():
        data[section.key] = section.export(subject)
    return data


def erase_customer(user: User) -> ErasureResult:
    """Anonymise the customer in one transaction. Any blocker returns a refusal and writes
    nothing. The view handles fresh authentication, rate limits and `logout(request)`."""
    _check_customer(user)
    old_email = user.email
    language = user.language
    subject = _subject(user)
    with transaction.atomic():
        ordered = privacy.sections()
        for section in ordered:
            section.lock(subject)
        # The row may have been erased while this call waited for the locks.
        fresh = User.objects.get(pk=user.pk)
        _check_customer(fresh)
        found: set[str] = set()
        for section in ordered:
            found.update(section.blockers(subject))
        if found:
            return ErasureResult(done=False, blockers=tuple(_ordered(found)))
        counts: dict[str, int] = {}
        for section in ordered:
            for name, n in section.erase(subject).items():
                counts[f"{section.key}.{name}"] = n
        hooks.fire_user_deactivated(user.pk)
        log_activity("customer.erased", actor=user, obj=user, data={"counts": counts})
        transaction.on_commit(lambda: _send_erased_mail(old_email, language))
    user.refresh_from_db()
    return ErasureResult(done=True, counts=counts)


def _send_erased_mail(to: str, language: str) -> None:
    """Confirmation to the OLD address, direct (not the outbox: the account is gone). A mail
    failure is logged without the address and never undoes the erasure."""
    try:
        with translation.override(language):
            context = {"SITE_URL": settings.SITE_URL}
            subject = " ".join(
                render_to_string("account/email/account_erased_subject.txt", context).split()
            )
            body = render_to_string("account/email/account_erased_message.txt", context)
        EmailMessage(subject, body, to=[to]).send()
    except Exception:
        logger.warning("account-erased confirmation mail failed")
