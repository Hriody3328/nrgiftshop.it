"""Shared helpers of the marketing services."""

from typing import Any

from django.contrib.auth import get_user_model
from django.utils.translation import gettext_noop

from apps.accounts.actors import SYSTEM, is_owner
from apps.audit.services import log_activity

from ..errors import Msg, PermissionDeniedError
from ..models import Coupon


def require_owner(actor: Any, what: str = "This action") -> Any:
    """Re-read the actor from the DB (a user demoted or deactivated while the request waited is
    refused) and require the owner role. SYSTEM (jobs, seeds) passes. Returns the fresh actor."""
    if actor is SYSTEM:
        return actor
    user_model = get_user_model()
    fresh = user_model.objects.filter(pk=getattr(actor, "pk", 0)).first()
    if fresh is None or not is_owner(fresh):
        raise PermissionDeniedError(Msg(gettext_noop("%(what)s is for the owner only."), what=what))
    return fresh


def audit(actor: Any, action: str, coupon: Coupon, **data: Any) -> None:
    """One ActivityLog row (K27): coupon id and code, field names, counts; never an email."""
    log_activity(
        action,
        actor=None if actor is SYSTEM else actor,
        obj=coupon,
        data={"coupon_id": coupon.pk, "code": coupon.code, **data},
    )
