"""Shared helpers of the content services."""

from typing import Any

from django.contrib.auth import get_user_model

from apps.accounts.actors import SYSTEM, is_owner

from ..errors import NotOwner


def require_owner(actor: Any) -> Any:
    """Re-read the actor from the DB (a user demoted or deactivated while the request waited is
    refused) and require the owner role. SYSTEM (jobs, seeds) passes. Returns the fresh actor."""
    if actor is SYSTEM:
        return actor
    user_model = get_user_model()
    fresh = user_model.objects.filter(pk=getattr(actor, "pk", 0)).first()
    if fresh is None or not is_owner(fresh):
        raise NotOwner()
    return fresh
