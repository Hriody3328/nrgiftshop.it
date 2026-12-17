"""Owner tools for the Verified badge (plan-008 F15). Only the customer profile lock is taken
(lock step 7). B3 adds `owner_grant_verified` here."""

from django.utils.translation import gettext_noop

from apps.accounts.models import Role, User
from apps.accounts.services import revoke_verified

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
    text = (reason or "").strip()
    if not text:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
    return revoke_verified(_target(customer_id), text[:REASON_MAX], actor=who)
