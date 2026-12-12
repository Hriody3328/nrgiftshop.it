"""Who is acting: a user or the SYSTEM marker. Shared by every service layer above accounts."""

from .models import Role, User


class _System:
    """Marker for code running without a person (seed, jobs). May do owner-only things."""

    def __repr__(self) -> str:
        return "SYSTEM"


SYSTEM = _System()
Actor = User | _System


def is_owner(actor: object) -> bool:
    return actor is SYSTEM or (
        isinstance(actor, User) and actor.is_active and actor.role == Role.OWNER
    )


def is_portal_user(actor: object) -> bool:
    """Owner, staff or SYSTEM (customers, inactive users and None are not)."""
    return actor is SYSTEM or (
        isinstance(actor, User) and actor.is_active and actor.role in (Role.OWNER, Role.STAFF)
    )
