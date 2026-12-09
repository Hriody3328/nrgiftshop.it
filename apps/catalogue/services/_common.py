"""Helpers shared by the service modules: actors, role checks, activity log, row locks."""

from collections.abc import Iterable
from typing import Any

from django.db import transaction
from django.db.models.fields.files import FieldFile

from apps.accounts.models import Role, User
from apps.audit.services import log_activity

from ..errors import PermissionDeniedError
from ..models import Product


class _System:
    """Marker for code running without a person (seed, jobs). May do owner-only things."""

    def __repr__(self) -> str:
        return "SYSTEM"


SYSTEM = _System()
Actor = User | _System


def require_actor(actor: object) -> None:
    """Refuse None, customers and inactive users. Owner, staff and SYSTEM pass."""
    if actor is SYSTEM:
        return
    if (
        not isinstance(actor, User)
        or not actor.is_active
        or actor.role
        not in (
            Role.OWNER,
            Role.STAFF,
        )
    ):
        raise PermissionDeniedError("A staff or owner actor is required.")


def is_owner(actor: object) -> bool:
    return actor is SYSTEM or (
        isinstance(actor, User) and actor.is_active and actor.role == Role.OWNER
    )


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
