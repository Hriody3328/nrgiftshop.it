"""Owner tools for the Verified badge (plan-008 F15, F19). Only the customer profile lock is taken
(lock step 7)."""

from django.db import transaction
from django.utils.translation import gettext_noop

from apps.accounts.models import Role, User
from apps.accounts.services import grant_verified, revoke_verified
from apps.audit.models import ActivityLog
from apps.core.privacy import ERASED_DOMAIN
from apps.notify.models import Channel
from apps.notify.services import notify

from .. import emails
from ..errors import Msg, ValidationFailed
from ._common import Actor, fresh_actor

REASON_MAX = 200


def _target(customer_id: int) -> User:
    """An active, non-erased customer, else ValidationFailed (the view answers 404)."""
    user = User.objects.filter(
        pk=customer_id, role=Role.CUSTOMER, is_active=True, erased_at__isnull=True
    ).first()
    if user is None:
        raise ValidationFailed(errors={"customer": [Msg(gettext_noop("No such customer."))]})
    return user


def owner_revoke_verified(customer_id: int, *, actor: Actor, reason: str) -> bool:
    """Owner only; the reason is required. Takes Verified away; `revoke_verified` logs the
    actor and the reason (`reason[:200]`). No mail. True only when the badge was set before."""
    who = fresh_actor(actor, owner_only=True, what="Removing Verified")
    text = _need_reason(reason)
    return revoke_verified(_target(customer_id), text, actor=who)


def _need_reason(reason: str) -> str:
    text = (reason or "").strip()
    if not text:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
    return text[:REASON_MAX]


def owner_grant_verified(customer_id: int, *, actor: Actor, reason: str) -> bool:
    """Owner only; the reason is required. Marks the customer Verified by hand (`grant_verified`
    logs the actor, the source `owner` and the reason) and, on a real change, queues the "You are
    now Verified" mail in the same transaction. True only when the badge changed."""
    who = fresh_actor(actor, owner_only=True, what="Making a customer Verified")
    text = _need_reason(reason)
    user = _target(customer_id)
    with transaction.atomic():
        if not grant_verified(user, "owner", actor=who, reason=text):
            return False
        if user.email and not user.email.lower().endswith(ERASED_DOMAIN):
            log_id = (
                ActivityLog.objects.filter(
                    action="customer.verified_granted",
                    object_type="accounts.user",
                    object_id=str(user.pk),
                )
                .order_by("-pk")
                .values_list("pk", flat=True)
                .first()
            )
            notify(
                template="customer_verified",
                channel=Channel.EMAIL,
                user=user,
                context={"name": user.full_name, "account_url": emails.account_url(user.language)},
                language=user.language,
                dedupe_key=f"customer-verified-{user.pk}-owner-{log_id}",
            )
    return True
