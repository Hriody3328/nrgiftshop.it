"""Supplier writes (F2). Staff and owner create and edit; only the owner (de)activates.

Logs hold ids and field names only, never values (S7: names, phones and emails are PII).
"""

import re
from datetime import datetime

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils.translation import gettext_noop

from apps.shop.validators import normalize_phone

from ..errors import (
    Msg,
    NothingChangedError,
    PermissionDeniedError,
    StaleEditError,
    ValidationFailed,
)
from ..models import Supplier
from ._common import SYSTEM, Actor, fresh_actor, is_owner, log, require_actor

_VAT_RE = re.compile(r"^[A-Z0-9]+$")
FIELDS = ("name", "phone", "email", "vat_no", "notes")
_DUPLICATE = gettext_noop("A supplier with this name already exists.")


def _single_line(value: str, field: str, limit: int, *, required: bool = False) -> str:
    text = (value or "").strip()
    if required and not text:
        raise ValidationFailed(errors={field: [gettext_noop("This field is required.")]})
    if len(text) > limit or "\n" in text or "\r" in text:
        raise ValidationFailed(
            errors={
                field: [Msg(gettext_noop("Use at most %(n)d characters on one line."), n=limit)]
            }
        )
    return text


def _clean(name: str, phone: str, email: str, vat_no: str, notes: str) -> dict[str, str]:
    """Normalise and validate the five editable fields; collects every error (422)."""
    errors: dict[str, list[str]] = {}
    out: dict[str, str] = {}
    for field, fn in (
        ("name", lambda: _single_line(name, "name", 120, required=True)),
        ("phone", lambda: normalize_phone(phone or "")),
        ("email", lambda: _clean_email(email)),
        ("vat_no", lambda: _clean_vat(vat_no)),
        ("notes", lambda: _clean_notes(notes)),
    ):
        try:
            out[field] = fn()
        except ValidationFailed as exc:
            errors[field] = exc.errors.get(field) or exc.reasons
        except ValueError as exc:
            errors[field] = [str(exc)]
    if errors:
        raise ValidationFailed(errors=errors)
    return out


def _clean_email(email: str) -> str:
    text = _single_line(email, "email", 254).lower()
    if text:
        try:
            validate_email(text)
        except ValidationError:
            raise ValidationFailed(errors={"email": ["Enter a valid email address."]}) from None
    return text


def _clean_vat(vat_no: str) -> str:
    text = re.sub(r"[\s.]", "", vat_no or "").upper()
    if len(text) > 20 or (text and not _VAT_RE.match(text)):
        raise ValidationFailed(
            errors={"vat_no": ["Use up to 20 letters and digits (spaces and dots are removed)."]}
        )
    return text


def _clean_notes(notes: str) -> str:
    text = (notes or "").strip()
    if len(text) > 500:
        raise ValidationFailed(errors={"notes": ["Use at most 500 characters."]})
    return text


def _created_by(actor: Actor) -> Actor | None:
    return None if actor is SYSTEM else actor


def _duplicate_error() -> ValidationFailed:
    return ValidationFailed(errors={"name": [_DUPLICATE]})


def create_supplier(
    *,
    actor: Actor | None,
    name: str,
    phone: str = "",
    email: str = "",
    vat_no: str = "",
    notes: str = "",
) -> Supplier:
    require_actor(actor)
    data = _clean(name, phone, email, vat_no, notes)
    with transaction.atomic():
        who = fresh_actor(actor)
        if Supplier.objects.filter(name__iexact=data["name"]).exists():
            raise _duplicate_error()
        supplier = _insert(who, data)
        log(
            who,
            "stock.supplier_created",
            object_type="stock.supplier",
            object_id=supplier.pk,
            data={"fields": [f for f in FIELDS if data[f]]},
        )
    return supplier


def _insert(who: Actor, data: dict[str, str]) -> Supplier:
    """Create under a savepoint: a lost UNIQUE(Lower(name)) race becomes a 422, not a 500."""
    try:
        with transaction.atomic():
            return Supplier.objects.create(created_by=_created_by(who), **data)
    except IntegrityError:
        raise _duplicate_error() from None


def quick_supplier(*, actor: Actor | None, name: str) -> Supplier:
    """Add from the purchase form. An active supplier with the same name (any letter case) is
    returned as it is; an inactive one is refused (L3); a lost race returns the winner."""
    require_actor(actor)
    clean = _clean(name, "", "", "", "")
    with transaction.atomic():
        who = fresh_actor(actor)
        existing = Supplier.objects.filter(name__iexact=clean["name"]).first()
        if existing is None:
            try:
                return _create_quick(who, clean)
            except ValidationFailed:
                existing = Supplier.objects.filter(name__iexact=clean["name"]).first()
                if existing is None:
                    raise
        if not existing.active:
            raise ValidationFailed(
                errors={"name": [gettext_noop("A deactivated supplier has this name.")]}
            )
        return existing


def _create_quick(who: Actor, clean: dict[str, str]) -> Supplier:
    supplier = _insert(who, clean)
    log(
        who,
        "stock.supplier_created",
        object_type="stock.supplier",
        object_id=supplier.pk,
        data={"fields": ["name"]},
    )
    return supplier


def update_supplier(
    supplier_id: int,
    *,
    actor: Actor | None,
    loaded_at: datetime,
    name: str,
    phone: str = "",
    email: str = "",
    vat_no: str = "",
    notes: str = "",
) -> Supplier:
    """Edit the five fields. Stale form -> StaleEditError; no change -> NothingChangedError.
    A missing supplier raises Supplier.DoesNotExist (the portal answers 404)."""
    require_actor(actor)
    data = _clean(name, phone, email, vat_no, notes)
    with transaction.atomic():
        supplier = Supplier.objects.select_for_update(no_key=True, of=("self",)).get(pk=supplier_id)
        who = fresh_actor(actor)
        if not supplier.active and not is_owner(who):
            raise PermissionDeniedError(
                gettext_noop("A deactivated supplier is for the owner only.")
            )
        if supplier.updated_at != loaded_at:
            raise StaleEditError(gettext_noop("This supplier was changed by someone else."))
        changed = [f for f in FIELDS if getattr(supplier, f) != data[f]]
        if not changed:
            raise NothingChangedError(gettext_noop("Nothing changed."))
        if (
            "name" in changed
            and Supplier.objects.filter(name__iexact=data["name"]).exclude(pk=supplier.pk).exists()
        ):
            raise _duplicate_error()
        for field in changed:
            setattr(supplier, field, data[field])
        try:
            with transaction.atomic():
                supplier.save()
        except IntegrityError:
            raise _duplicate_error() from None
        log(
            who,
            "stock.supplier_updated",
            object_type="stock.supplier",
            object_id=supplier.pk,
            data={"fields": changed},
        )
    return supplier


def set_supplier_active(supplier_id: int, active: bool, *, actor: Actor | None) -> Supplier:
    """Owner only. Setting the state it already has writes nothing."""
    require_actor(actor)
    with transaction.atomic():
        supplier = Supplier.objects.select_for_update(no_key=True, of=("self",)).get(pk=supplier_id)
        who = fresh_actor(actor, owner_only=True, what="Deactivating a supplier")
        if supplier.active == active:
            return supplier
        supplier.active = active
        supplier.save(update_fields=["active", "updated_at"])
        log(
            who,
            "stock.supplier_reactivated" if active else "stock.supplier_deactivated",
            object_type="stock.supplier",
            object_id=supplier.pk,
        )
    return supplier
