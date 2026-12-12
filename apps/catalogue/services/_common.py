"""Helpers shared by the service modules: actors, role checks, activity log, row locks."""

from collections.abc import Iterable
from typing import Any

from django.db import transaction
from django.db.models.fields.files import FieldFile

from apps.accounts.actors import SYSTEM, Actor, is_owner, is_portal_user
from apps.audit.services import log_activity

from ..errors import PermissionDeniedError
from ..models import Product

__all__ = [
    "SYSTEM",
    "Actor",
    "delete_files_on_commit",
    "is_owner",
    "is_portal_user",
    "lock_product",
    "log",
    "require_actor",
    "require_owner",
]


def require_actor(actor: object) -> None:
    """Refuse None, customers and inactive users. Owner, staff and SYSTEM pass."""
    if not is_portal_user(actor):
        raise PermissionDeniedError("A staff or owner actor is required.")


def require_owner(actor: object, what: str = "This action") -> None:
    if not is_owner(actor):
        raise PermissionDeniedError(f"{what} is for the owner only.")


def log(
    actor: Actor,
    action: str,
    *,
    object_type: str = "catalogue.product",
    object_id: int | str,
    data: dict[str, Any] | None = None,
) -> None:
    """One ActivityLog row. `data` holds ids, SKUs, prices and field names only (no PII)."""
    log_activity(
        action,
        actor=None if actor is SYSTEM else actor,  # type: ignore[arg-type]
        object_type=object_type,
        object_id=object_id,
        data=data,
    )


def lock_product(product_id: int) -> Product:
    """Row lock; must run inside a transaction. Serialises edits of one product."""
    return Product.objects.select_for_update().get(pk=product_id)


def delete_files_on_commit(files: Iterable[FieldFile]) -> None:
    """Remove stored files after the surrounding transaction commits (not on rollback)."""
    targets = [(f.storage, f.name) for f in files if f and f.name]

    def _delete() -> None:
        for storage, name in targets:
            storage.delete(name)

    transaction.on_commit(_delete)
