"""Helpers shared by the stock services: actors (S1), money and quantity bounds (S6), log."""

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext_noop

from apps.accounts.actors import SYSTEM, Actor, is_owner, is_portal_user
from apps.accounts.models import User
from apps.audit.services import log_activity
from apps.core.money import quantize_money

from ..errors import Msg, PermissionDeniedError, ValidationFailed
from ..models import MAX_CREDIT, MAX_QTY, MAX_UNIT_COST

__all__ = [
    "SYSTEM",
    "Actor",
    "check_credit",
    "check_qty",
    "check_unit_cost",
    "fresh_actor",
    "is_owner",
    "is_portal_user",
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
        raise PermissionDeniedError(Msg(gettext_noop("%(what)s is for the owner only."), what=what))


def fresh_actor(
    actor: Actor | None, *, owner_only: bool = False, what: str = "This action"
) -> Actor:
    """S1: re-read the actor's role and `is_active` from the DB. Call it AFTER taking the
    locks, so a user deactivated or demoted while the request waited is refused."""
    require_actor(actor)
    if isinstance(actor, User):
        actor = User.objects.get(pk=actor.pk)
        require_actor(actor)
    if owner_only:
        require_owner(actor, what)
    return actor  # type: ignore[return-value]


def log(
    actor: Actor,
    action: str,
    *,
    object_type: str,
    object_id: int | str,
    data: dict[str, Any] | None = None,
) -> None:
    """One ActivityLog row. `data` holds ids, SKUs and field names, never PII or free text."""
    log_activity(
        action,
        actor=None if actor is SYSTEM else actor,  # type: ignore[arg-type]
        object_type=object_type,
        object_id=object_id,
        data=data,
    )


def check_qty(value: int, field: str = "qty", *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("Quantities are integers")
    if not minimum <= value <= MAX_QTY:
        raise ValidationFailed(
            errors={
                field: [
                    Msg(
                        gettext_noop("Enter a quantity from %(min)d to %(max)d."),
                        min=minimum,
                        max=MAX_QTY,
                    )
                ]
            }
        )
    return value


def _money(value: Decimal, field: str, upper: int) -> Decimal:
    if isinstance(value, float):
        raise TypeError("Use Decimal for money, not float")
    amount = Decimal(value)
    if not amount.is_finite():
        raise ValidationFailed(
            errors={field: [gettext_noop("Enter a valid amount with at most 2 decimals.")]}
        )
    if not 0 <= amount < upper:  # before rounding: a huge value cannot be quantized at all
        raise ValidationFailed(errors={field: [gettext_noop("This amount is out of range.")]})
    if amount != quantize_money(amount):
        raise ValidationFailed(
            errors={field: [gettext_noop("Enter a valid amount with at most 2 decimals.")]}
        )
    return amount


def check_unit_cost(value: Decimal, field: str = "unit_cost") -> Decimal:
    """0 <= cost < 100,000.00, finite, at most 2 decimals. Floats raise TypeError."""
    return _money(value, field, MAX_UNIT_COST)


def check_credit(value: Decimal, field: str = "credit_amount") -> Decimal:
    """0 <= amount < 10^8, finite, at most 2 decimals."""
    return _money(value, field, MAX_CREDIT)
