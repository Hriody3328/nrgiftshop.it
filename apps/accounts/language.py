"""Which language a user is spoken to in.

The portal is English only (owner, 2026-12-21): owner and staff always get English, on the portal
pages, on their auth pages and in every alert or mail sent to them. Customers keep their own
`User.language` (the shop stays Italian / English)."""

from typing import Any

from .models import Language, Role

STAFF_LANGUAGE: str = Language.EN
_STAFF_ROLES = frozenset({Role.OWNER, Role.STAFF})


def is_staff_role(user: Any) -> bool:
    return getattr(user, "role", None) in _STAFF_ROLES


def language_of(user: Any) -> str:
    """English for owner and staff; the stored language for a customer."""
    if is_staff_role(user):
        return STAFF_LANGUAGE
    return str(getattr(user, "language", None) or Language.IT)
