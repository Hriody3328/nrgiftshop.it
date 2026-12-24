"""Helpers shared by the settings services: owner check, singleton lock, input cleaning, log."""

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Model

from apps.accounts.actors import SYSTEM, Actor, is_owner
from apps.accounts.models import Role, User
from apps.audit.services import log_activity
from apps.core.money import MAX_AMOUNT, quantize_money

from ..errors import PermissionDeniedError, StaleEditError, ValidationFailed
from ..models import CapZone, ShopSettings
from ..validators import parse_caps

TEXT_LOG_LIMIT = 200
ACTION = "shop.settings_changed"

Errors = dict[str, list[str]]


def require_owner(actor: object) -> None:
    if not is_owner(actor):
        raise PermissionDeniedError("Shop settings are for the owner only.")


def lock_settings(actor: Actor | None, loaded_at: datetime, stamp_field: str) -> ShopSettings:
    """Row-lock the singleton (inside a transaction), re-read the actor, check the page stamp.

    The re-read closes the gap where an owner was demoted or deactivated after the request
    began (plan-017 A19)."""
    row = ShopSettings.objects.select_for_update().get(pk=1)
    if (
        actor is not SYSTEM
        and not User.objects.select_for_update(no_key=True)
        .filter(
            pk=actor.pk,  # type: ignore[union-attr]
            role=Role.OWNER,
            is_active=True,
        )
        .exists()
    ):
        raise PermissionDeniedError("Shop settings are for the owner only.")
    if getattr(row, stamp_field) != loaded_at:
        raise StaleEditError("These settings were changed after this form was opened.")
    return row


def raise_if(errors: Errors) -> None:
    if errors:
        raise ValidationFailed(errors=errors)


def add_error(errors: Errors, field: str, message: str) -> None:
    errors.setdefault(field, []).append(message)


def clean_money(
    value: object,
    field: str,
    errors: Errors,
    *,
    positive: bool = False,
    nullable: bool = False,
) -> Decimal | None:
    """Finite, in bounds (>= 0, or > 0 when `positive`, < MAX_AMOUNT), rounded to 2 places."""
    if value is None or value == "":
        if not nullable:
            add_error(errors, field, "An amount is required.")
        return None
    if isinstance(value, bool | float):
        add_error(errors, field, "Enter a valid amount.")
        return None
    try:
        amount = Decimal(value)  # type: ignore[arg-type]
    except (InvalidOperation, ValueError, TypeError):
        add_error(errors, field, "Enter a valid amount.")
        return None
    if not amount.is_finite():
        add_error(errors, field, "Enter a valid amount.")
        return None
    if amount < 0 or (positive and amount <= 0):
        add_error(
            errors,
            field,
            "The amount must be more than zero." if positive else "The amount cannot be negative.",
        )
        return None
    try:
        cleaned = quantize_money(amount)
    except InvalidOperation:  # too many digits to round
        add_error(errors, field, "The amount is too large.")
        return None
    if cleaned >= MAX_AMOUNT:
        add_error(errors, field, "The amount is too large.")
        return None
    if positive and cleaned <= 0:
        add_error(errors, field, "The amount must be more than zero.")
        return None
    return cleaned


def clean_text(
    value: str, field: str, errors: Errors, *, max_len: int, required: bool = False, lines: int = 1
) -> str:
    text = (value or "").strip()
    if required and not text:
        add_error(errors, field, "This field is required.")
    if len(text) > max_len:
        add_error(errors, field, f"At most {max_len} characters.")
    if lines > 1 and len(text.splitlines()) > lines:
        add_error(errors, field, f"At most {lines} lines.")
    if lines == 1 and ("\n" in text or "\r" in text):
        add_error(errors, field, "Use a single line.")
    return text


def loggable(value: Any) -> Any:
    """JSON value for the activity log: Decimals as strings, text cut to 200 chars."""
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, list):
        return [loggable(v) for v in value]
    text = str(value)
    return text if len(text) <= TEXT_LOG_LIMIT else text[:TEXT_LOG_LIMIT]


def apply_changes(obj: Model, new_values: Mapping[str, Any]) -> dict[str, list[Any]]:
    """Set the fields that differ on `obj`; return {field: [old, new]} (log-ready)."""
    changes: dict[str, list[Any]] = {}
    for name, new in new_values.items():
        old = getattr(obj, name)
        if old != new:
            changes[name] = [loggable(old), loggable(new)]
            setattr(obj, name, new)
    return changes


def log_change(actor: Actor | None, section: str, data: dict[str, Any]) -> None:
    """One ActivityLog row per save. Settings are the shop's own public business data."""
    log_activity(
        ACTION,
        actor=None if actor is SYSTEM else actor,  # type: ignore[arg-type]
        object_type="shop.settings",
        object_id="1",
        data={"section": section, **data},
    )


def clean_caps(value: object, field: str, errors: Errors) -> list[str] | None:
    """Raw text (or a list of tokens) -> sorted unique CAPs; None and an error when invalid."""
    text = value if isinstance(value, str) else " ".join(str(v) for v in (value or []))  # type: ignore[attr-defined]
    try:
        return parse_caps(text)
    except ValueError as exc:
        add_error(errors, field, str(exc))
        return None


def sync_caps(kind: str, caps: list[str]) -> dict[str, list[str]] | None:
    """Make the CapZone rows of `kind` equal `caps`; return {"added", "removed"} or None."""
    existing = set(CapZone.objects.filter(kind=kind).values_list("cap", flat=True))
    wanted = set(caps)
    added, removed = sorted(wanted - existing), sorted(existing - wanted)
    if removed:
        CapZone.objects.filter(kind=kind, cap__in=removed).delete()
    if added:
        CapZone.objects.bulk_create([CapZone(kind=kind, cap=c) for c in added])
    return {"added": added, "removed": removed} if added or removed else None
