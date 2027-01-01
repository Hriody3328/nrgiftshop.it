"""Which kind of account may be signed in on which site (plan-028, D0016): staff and the owner
only on the portal, customers only on the shop. The one rule; every caller asks it."""

from typing import Any

from apps.core.hosts import Face

from .models import Role


def kind_allowed(user: Any, face: Face) -> bool:
    customer = getattr(user, "role", None) == Role.CUSTOMER
    if face is Face.PORTAL:
        return not customer
    if face is Face.SHOP:
        return customer
    return face is Face.SINGLE
