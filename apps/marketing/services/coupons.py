"""Coupon writes (plan-011 K25-K27): create, update, pause, resume, end now, generate_code.

Owner-only, re-checked on a fresh actor inside the transaction. Every write sets `updated_at`
explicitly (the stamp of K16 / K25) and lists it in `update_fields`; there is no
`QuerySet.update()` on Coupon. Audit rows carry ids, field names and counts, never emails.
"""

import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.catalogue.models import Category, Product

from .. import identity
from ..errors import (
    CouponNotFound,
    CouponStateError,
    LockedField,
    Msg,
    StaleCoupon,
    ValidationFailed,
)
from ..models import (
    MAX_VALUE,
    AppliesTo,
    Coupon,
    CouponKind,
    CouponRecipient,
    CouponStatus,
    CouponTarget,
    CouponUse,
    TargetMode,
    UseState,
)
from ._common import audit, require_owner

MAX_RECIPIENTS = 50
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # no I, L, O, U
LOCKED_FIELDS = ("code", "kind", "value", "max_discount")  # K26
_SCALARS = (
    "code", "name", "text_it", "text_en", "status", "kind", "value", "max_discount", "starts_at",
    "ends_at", "min_subtotal", "applies_to", "max_uses", "max_uses_per_customer", "personal",
)  # fmt: skip
_TARGETS = ("include_categories", "include_products", "exclude_categories", "exclude_products")


@dataclass(frozen=True)
class CouponInput:
    """Everything the owner form posts. `recipients` are raw email lines (one per entry)."""

    code: str
    name: str
    kind: str
    value: Decimal = Decimal("0")
    text_it: str = ""
    text_en: str = ""
    status: str = CouponStatus.ACTIVE
    max_discount: Decimal | None = None
    starts_at: datetime | None = None  # None: now
    ends_at: datetime | None = None
    min_subtotal: Decimal | None = None
    applies_to: str = AppliesTo.ALL
    include_categories: tuple[int, ...] = ()
    include_products: tuple[int, ...] = ()
    exclude_categories: tuple[int, ...] = ()
    exclude_products: tuple[int, ...] = ()
    max_uses: int | None = None
    max_uses_per_customer: int | None = 1
    personal: bool = False
    recipients: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Clean:
    """Validated, normalised values (`Coupon` columns + target ids + recipient email keys)."""

    scalars: dict[str, Any]
    targets: dict[str, tuple[int, ...]]
    emails: dict[str, str]  # email_key -> typed email (lower-cased)


def _money(value: Any, field_name: str, errors: dict[str, list[str]], *, required: bool) -> Any:
    if value is None or value == "":
        if required:
            errors.setdefault(field_name, []).append(Msg(gettext_noop("This field is required.")))
        return None
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        errors.setdefault(field_name, []).append(Msg(gettext_noop("Enter a valid amount.")))
        return None
    if not 0 <= amount < MAX_VALUE:
        errors.setdefault(field_name, []).append(Msg(gettext_noop("Enter a valid amount.")))
        return None
    return amount


def _positive_int(value: Any, field_name: str, errors: dict[str, list[str]]) -> int | None:
    if value is None or value == "":
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value < 2**31:
        errors.setdefault(field_name, []).append(
            Msg(gettext_noop("Enter a whole number of 1 or more."))
        )
        return None
    return value


def _existing(
    model: Any, ids: Iterable[int], field_name: str, errors: dict[str, list[str]]
) -> tuple[int, ...]:
    wanted = tuple(dict.fromkeys(int(i) for i in ids))
    if wanted and model.objects.filter(pk__in=wanted).count() != len(wanted):
        errors.setdefault(field_name, []).append(Msg(gettext_noop("Choose items that exist.")))
    return wanted


def _recipients(raw: Iterable[str], errors: dict[str, list[str]]) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in raw:
        text = (line or "").strip()
        if not text:
            continue
        try:
            validate_email(text)
        except ValidationError:
            errors.setdefault("recipients", []).append(
                Msg(gettext_noop("Enter valid email addresses, one per line."))
            )
            continue
        key = identity.email_key(text)
        if key:
            found.setdefault(key, text.lower())
    if len(found) > MAX_RECIPIENTS:
        errors.setdefault("recipients", []).append(Msg(gettext_noop("At most 50 recipients.")))
    return found


def clean(data: CouponInput, *, now: datetime) -> Clean:
    """Validate a form (K1, K3, R15, Q5). Raises `ValidationFailed` with every field error."""
    errors: dict[str, list[str]] = {}

    def err(name: str, text: str) -> None:
        errors.setdefault(name, []).append(text)

    code = identity.normalize_code(data.code)
    if code is None:
        err(
            "code",
            Msg(
                gettext_noop(
                    "Use 3 to 40 letters, digits or hyphens; start with a letter or digit."
                )
            ),
        )
    name = (data.name or "").strip()
    if not name or len(name) > 120:
        err("name", Msg(gettext_noop("Enter a name of up to 120 characters.")))
    for fname in ("text_it", "text_en"):
        if len(getattr(data, fname) or "") > 160:
            err(fname, Msg(gettext_noop("At most 160 characters.")))
    if data.status not in CouponStatus.values:
        err("status", Msg(gettext_noop("Choose a valid status.")))
    if data.kind not in CouponKind.values:
        err("kind", Msg(gettext_noop("Choose a valid type.")))
    if data.applies_to not in AppliesTo.values:
        err("applies_to", Msg(gettext_noop("Choose where the code applies.")))

    value = (
        _money(data.value, "value", errors, required=True)
        if data.kind != CouponKind.FREE_SHIPPING
        else Decimal("0.00")
    )
    max_discount = _money(data.max_discount, "max_discount", errors, required=False)
    if (
        data.kind == CouponKind.PERCENT
        and value is not None
        and not Decimal("0.01") <= value <= 100
    ):
        err("value", Msg(gettext_noop("A percentage must be between 0.01 and 100.")))
    if data.kind == CouponKind.AMOUNT and value is not None and value <= 0:
        err("value", Msg(gettext_noop("The amount must be more than zero.")))
    if data.kind == CouponKind.PERCENT and max_discount is not None and max_discount <= 0:
        err("max_discount", Msg(gettext_noop("The maximum discount must be more than zero.")))
    if data.kind != CouponKind.PERCENT:
        max_discount = None  # a cap only makes sense for a percentage
    starts_at = data.starts_at or now
    if data.ends_at is not None and data.ends_at <= starts_at:
        err("ends_at", Msg(gettext_noop("The end must be after the start.")))
    min_subtotal = _money(data.min_subtotal, "min_subtotal", errors, required=False)
    max_uses = _positive_int(data.max_uses, "max_uses", errors)
    per_customer = _positive_int(data.max_uses_per_customer, "max_uses_per_customer", errors)

    applies_to = data.applies_to
    if data.kind == CouponKind.FREE_SHIPPING:  # scope never matters for shipping (K8): store none
        applies_to = AppliesTo.ALL
        targets: dict[str, tuple[int, ...]] = dict.fromkeys(_TARGETS, ())
    else:
        targets = {
            "include_categories": _existing(
                Category, data.include_categories, "include_categories", errors
            ),
            "include_products": _existing(
                Product, data.include_products, "include_products", errors
            ),
            "exclude_categories": _existing(
                Category, data.exclude_categories, "exclude_categories", errors
            ),
            "exclude_products": _existing(
                Product, data.exclude_products, "exclude_products", errors
            ),
        }
    if applies_to == AppliesTo.CATEGORIES and not targets["include_categories"]:
        err("include_categories", Msg(gettext_noop("Choose at least one category.")))
    if applies_to == AppliesTo.PRODUCTS and not targets["include_products"]:
        err("include_products", Msg(gettext_noop("Choose at least one product.")))
    if applies_to == AppliesTo.CATEGORIES:
        targets["include_products"] = ()
    elif applies_to == AppliesTo.PRODUCTS:
        targets["include_categories"] = ()
    else:
        targets["include_categories"] = targets["include_products"] = ()

    emails = _recipients(data.recipients, errors) if data.personal else {}
    if data.personal and not emails:
        err("recipients", Msg(gettext_noop("A personal coupon needs at least one recipient.")))
    if errors:
        raise ValidationFailed(errors=errors)
    return Clean(
        scalars={
            "code": code, "name": name, "text_it": (data.text_it or "").strip(),
            "text_en": (data.text_en or "").strip(), "status": data.status, "kind": data.kind,
            "value": value, "max_discount": max_discount, "starts_at": starts_at,
            "ends_at": data.ends_at, "min_subtotal": min_subtotal, "applies_to": applies_to,
            "max_uses": max_uses, "max_uses_per_customer": per_customer,
            "personal": data.personal,
        },
        targets=targets,
        emails=emails,
    )  # fmt: skip


def _write_targets(coupon: Coupon, targets: dict[str, tuple[int, ...]]) -> None:
    rows: list[CouponTarget] = []
    for name, ids in targets.items():
        mode = TargetMode.INCLUDE if name.startswith("include") else TargetMode.EXCLUDE
        field_name = "category_id" if name.endswith("categories") else "product_id"
        rows.extend(CouponTarget(coupon=coupon, mode=mode, **{field_name: i}) for i in ids)
    CouponTarget.objects.bulk_create(rows)


def _write_recipients(coupon: Coupon, emails: dict[str, str]) -> None:
    """Replace the recipient rows; each email is matched to an account at save (Q5)."""
    user_model = get_user_model()
    accounts = {
        identity.email_key(u.email): u.pk
        for u in user_model.objects.filter(email__in=list(emails.values()) + list(emails))
        if u.email
    }
    CouponRecipient.objects.bulk_create(
        CouponRecipient(coupon=coupon, user_id=accounts.get(key), email_key=key) for key in emails
    )


def _unique_code_error() -> ValidationFailed:
    return ValidationFailed(errors={"code": [Msg(gettext_noop("This code is already in use."))]})


def generate_code(prefix: str = "", length: int = 8) -> str:
    """A random free code: `prefix` + `length` Crockford characters (`secrets`). Free = not
    taken at this moment (the unique constraint stays the final guard)."""
    for _ in range(20):
        code = prefix + "".join(secrets.choice(CROCKFORD) for _ in range(length))
        if not Coupon.objects.filter(code=code).exists():
            return code
    raise RuntimeError("could not find a free coupon code")  # pragma: no cover


def create_coupon(*, actor: Any, data: CouponInput) -> Coupon:
    now = timezone.now()
    with transaction.atomic():
        who = require_owner(actor, "Creating a coupon")
        cleaned = clean(data, now=now)
        if Coupon.objects.filter(code=cleaned.scalars["code"]).exists():
            raise _unique_code_error()
        try:
            with transaction.atomic():
                coupon = Coupon.objects.create(
                    **cleaned.scalars,
                    created_by=who if getattr(who, "pk", None) else None,
                    created_at=now,
                    updated_at=now,
                )
        except IntegrityError:
            raise _unique_code_error() from None
        _write_targets(coupon, cleaned.targets)
        _write_recipients(coupon, cleaned.emails)
        audit(who, "marketing.coupon.created", coupon, recipients=len(cleaned.emails))
        return coupon


def _locked_or_404(coupon_id: int) -> Coupon:
    try:
        return Coupon.objects.select_for_update().get(pk=coupon_id)
    except Coupon.DoesNotExist:
        raise CouponNotFound() from None


def update_coupon(coupon_id: int, *, actor: Any, loaded_at: datetime, data: CouponInput) -> Coupon:
    """Edit. Under the row lock: stale guard (`loaded_at` must equal `updated_at`, else 409),
    K26 locked fields after the first use (409), `max_uses` not below the used count (422)."""
    now = timezone.now()
    with transaction.atomic():
        who = require_owner(actor, "Editing a coupon")
        coupon = _locked_or_404(coupon_id)
        if loaded_at != coupon.updated_at:
            raise StaleCoupon()
        if data.starts_at is None:  # an edit that leaves the start empty keeps it
            data = replace(data, starts_at=coupon.starts_at)
        cleaned = clean(data, now=now)
        new = cleaned.scalars
        if CouponUse.objects.filter(coupon_id=coupon.pk).exists():
            locked = tuple(f for f in LOCKED_FIELDS if new[f] != getattr(coupon, f))
            if locked:
                raise LockedField(locked)
        used = CouponUse.objects.filter(
            coupon_id=coupon.pk, state__in=[UseState.RESERVED, UseState.CONSUMED]
        ).count()
        if new["max_uses"] is not None and new["max_uses"] < used:
            raise ValidationFailed(
                errors={
                    "max_uses": [
                        Msg(gettext_noop("Total uses cannot be below the uses already made."))
                    ]
                }
            )
        if new["code"] != coupon.code and Coupon.objects.filter(code=new["code"]).exists():
            raise _unique_code_error()
        changed = [f for f in _SCALARS if getattr(coupon, f) != new[f]]
        for f in changed:
            setattr(coupon, f, new[f])
        coupon.updated_at = now
        try:
            with transaction.atomic():
                coupon.save(update_fields=[*changed, "updated_at"])
        except IntegrityError:
            raise _unique_code_error() from None
        CouponTarget.objects.filter(coupon_id=coupon.pk).delete()
        _write_targets(coupon, cleaned.targets)
        CouponRecipient.objects.filter(coupon_id=coupon.pk).delete()
        _write_recipients(coupon, cleaned.emails)
        audit(
            who, "marketing.coupon.updated", coupon, fields=changed, recipients=len(cleaned.emails)
        )
        return coupon


def _set_status(coupon_id: int, actor: Any, status: str, action: str, what: str) -> Coupon:
    with transaction.atomic():
        who = require_owner(actor, what)
        coupon = _locked_or_404(coupon_id)
        if coupon.status != status:
            coupon.status = status
            coupon.updated_at = timezone.now()
            coupon.save(update_fields=["status", "updated_at"])
            audit(who, action, coupon)
        return coupon


def pause(coupon_id: int, *, actor: Any) -> Coupon:
    return _set_status(
        coupon_id, actor, CouponStatus.PAUSED, "marketing.coupon.paused", "Pausing a coupon"
    )


def resume(coupon_id: int, *, actor: Any) -> Coupon:
    return _set_status(
        coupon_id, actor, CouponStatus.ACTIVE, "marketing.coupon.resumed", "Resuming a coupon"
    )


def end_now(coupon_id: int, *, actor: Any) -> Coupon:
    """`ends_at = now`. Refused (409) before the start: pause it instead. Already ended: no-op."""
    with transaction.atomic():
        who = require_owner(actor, "Ending a coupon")
        coupon = _locked_or_404(coupon_id)
        now = timezone.now()
        if now <= coupon.starts_at:
            raise CouponStateError(
                Msg(gettext_noop("This coupon has not started yet: pause it instead."))
            )
        if coupon.ends_at is not None and coupon.ends_at <= now:
            return coupon
        coupon.ends_at = now
        coupon.updated_at = now
        coupon.save(update_fields=["ends_at", "updated_at"])
        audit(who, "marketing.coupon.ended", coupon)
        return coupon
