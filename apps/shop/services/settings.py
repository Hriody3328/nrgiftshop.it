"""Shop info and Payments pages (owner only). One stamp per page, one log row per save."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import IO, Any

from django.conf import settings as dj_settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from apps.accounts.actors import Actor
from apps.core.files import delete_files_on_commit
from apps.core.imaging import ImageRejected, normalize_image
from apps.core.uploads import validate_image_upload
from apps.core.validators import clean_line

from .. import hooks
from ..errors import ImageRejectedError
from ..models import (
    AB_EXPIRY_MINUTES,
    C_EXPIRY_HOURS,
    MAX_LINE_QTY,
    MAX_OPEN_UNPAID,
    MAX_ORDER_UNITS,
    MIN_DEPOSIT_WHEN_B,
    RETURN_WINDOW_DAYS,
    CapKind,
    RefusedDeposit,
    ShopSettings,
    default_tax_free_operators,
)
from ..validators import (
    check_social_url,
    normalize_phone,
    normalize_vat_number,
    normalize_whatsapp,
)
from ._common import (
    Errors,
    add_error,
    apply_changes,
    clean_caps,
    clean_money,
    clean_text,
    lock_settings,
    log_change,
    raise_if,
    require_owner,
    sync_caps,
)

LOGO_SIDE = 800


@dataclass(frozen=True)
class PaymentsInput:
    """Everything the Payments page saves, including the plan-005 order limits."""

    option_b_enabled: bool
    option_c_enabled: bool
    deposit_pct: int
    deposit_min: Decimal | int | str
    deposit_full_below: Decimal | int | str
    pay_later_limit: Decimal | int | str
    purchase_rates_include_vat: bool
    cod_caps: str | list[str]
    option_a_enabled: bool = True
    ab_expiry_minutes: int = 30
    c_expiry_hours: int = 48
    max_open_unpaid: int = 3
    max_line_qty: int = 10
    max_order_units: int = 30
    refused_deposit_default: str = RefusedDeposit.KEEP
    manual_confirm_enabled: bool = True
    tax_free_min: Decimal | int | str = Decimal("70.01")
    tax_free_operators: str | list[str] = field(default_factory=default_tax_free_operators)
    return_window_days: int | None = None  # plan-012; None keeps the current value


def _clean_int(value: object, field: str, bounds: tuple[int, int], errors: Errors) -> int | None:
    low, high = bounds
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        add_error(errors, field, f"Enter a whole number from {low} to {high}.")
        return None
    return value


def _process_logo(file: IO[bytes]) -> bytes:
    try:
        validate_image_upload(file, max_bytes=dj_settings.PRODUCT_IMAGE_MAX_BYTES)
        return normalize_image(
            file, max_side=LOGO_SIDE, max_pixels=dj_settings.IMAGE_MAX_PIXELS
        ).main
    except ValidationError as exc:
        raise ImageRejectedError(errors={"logo": list(exc.messages)}) from exc
    except ImageRejected as exc:
        raise ImageRejectedError(errors={"logo": [str(exc)]}) from exc


def _clean_shop_info(raw: dict[str, str]) -> dict[str, str]:
    errors: Errors = {}
    out: dict[str, str] = {
        "shop_name": clean_text(raw["shop_name"], "shop_name", errors, max_len=80, required=True),
        "legal_name": clean_text(raw["legal_name"], "legal_name", errors, max_len=120),
        "address_street": clean_text(raw["address_street"], "address_street", errors, max_len=150),
        "address_city": clean_text(raw["address_city"], "address_city", errors, max_len=80),
        "opening_hours_it": clean_text(
            raw["opening_hours_it"], "opening_hours_it", errors, max_len=500, lines=10
        ),
        "opening_hours_en": clean_text(
            raw["opening_hours_en"], "opening_hours_en", errors, max_len=500, lines=10
        ),
    }
    try:
        out["vat_number"] = normalize_vat_number(raw["vat_number"])
    except ValueError as exc:
        add_error(errors, "vat_number", str(exc))
    try:
        out["phone"] = normalize_phone(raw["phone"])
    except ValueError as exc:
        add_error(errors, "phone", str(exc))
    try:
        out["whatsapp"] = normalize_whatsapp(raw["whatsapp"])
    except ValueError as exc:
        add_error(errors, "whatsapp", str(exc))
    for network in ("instagram", "facebook"):
        try:
            out[f"{network}_url"] = check_social_url(raw[f"{network}_url"], network)
        except ValueError as exc:
            add_error(errors, f"{network}_url", str(exc))
    cap = (raw["address_cap"] or "").strip()
    if cap and not re.fullmatch(r"[0-9]{5}", cap):
        add_error(errors, "address_cap", "The CAP is 5 digits.")
    out["address_cap"] = cap
    province = (raw["address_province"] or "").strip().upper()
    if province and not re.fullmatch(r"[A-Z]{2}", province):
        add_error(errors, "address_province", "The province is 2 letters (for example FI).")
    out["address_province"] = province
    email = (raw["email"] or "").strip().lower()
    if email:
        try:
            validate_email(email)
        except ValidationError:
            add_error(errors, "email", "Enter a valid email address.")
        if len(email) > 254:
            add_error(errors, "email", "The email address is too long.")
    out["email"] = email
    raise_if(errors)
    return out


def update_shop_info(
    *,
    actor: Actor | None,
    loaded_at: datetime,
    shop_name: str,
    legal_name: str = "",
    vat_number: str = "",
    address_street: str = "",
    address_cap: str = "",
    address_city: str = "",
    address_province: str = "",
    phone: str = "",
    email: str = "",
    opening_hours_it: str = "",
    opening_hours_en: str = "",
    whatsapp: str = "",
    instagram_url: str = "",
    facebook_url: str = "",
    logo: IO[bytes] | None = None,
    clear_logo: bool = False,
) -> ShopSettings:
    """Save the Shop info page. Returns the settings row (unchanged when nothing differs)."""
    require_owner(actor)
    values = _clean_shop_info(
        {
            "shop_name": shop_name,
            "legal_name": legal_name,
            "vat_number": vat_number,
            "address_street": address_street,
            "address_cap": address_cap,
            "address_city": address_city,
            "address_province": address_province,
            "phone": phone,
            "email": email,
            "opening_hours_it": opening_hours_it,
            "opening_hours_en": opening_hours_en,
            "whatsapp": whatsapp,
            "instagram_url": instagram_url,
            "facebook_url": facebook_url,
        }
    )
    logo_bytes = _process_logo(logo) if logo is not None else None  # slow: outside the lock
    new_name = ""
    try:
        with transaction.atomic():
            row = lock_settings(actor, loaded_at, "shop_info_updated_at")
            changes = apply_changes(row, values)
            fields = list(changes)
            if logo_bytes is not None or (clear_logo and row.logo):
                old_name = row.logo.name if row.logo else ""
                if row.logo:
                    delete_files_on_commit([row.logo])  # snapshot of the old name, on commit only
                if logo_bytes is not None:
                    row.logo.save("logo.webp", ContentFile(logo_bytes), save=False)
                    new_name = row.logo.name or ""
                else:
                    row.logo = None
                changes["logo"] = [old_name, new_name]
                fields.append("logo")
            if changes:
                row.shop_info_updated_at = timezone.now()
                row.save(update_fields=[*fields, "shop_info_updated_at"])
                log_change(actor, "shop", {"changes": changes})
                hooks.fire_settings_changed("shop", getattr(actor, "pk", None), changes)
    except BaseException:
        if new_name:  # the transaction failed: do not leave an orphan file behind (A22)
            row.logo.storage.delete(new_name)
        raise
    return row


TAX_FREE_OPERATORS_MAX = 10
TAX_FREE_OPERATOR_LEN = 40
TAX_FREE_OTHER = "Other"  # reserved: the "Other" choice on the sale form


def _clean_operators(value: str | list[str], errors: Errors) -> list[str]:
    """Raw lines (or a list) -> at most 10 unique names of 1-40 characters; "Other" is reserved."""
    raw = value.splitlines() if isinstance(value, str) else list(value)
    names: list[str] = []
    seen: set[str] = set()
    for item in raw:
        try:
            name = clean_line(str(item), TAX_FREE_OPERATOR_LEN)
        except ValidationError:
            add_error(
                errors,
                "tax_free_operators",
                f"Use plain text of up to {TAX_FREE_OPERATOR_LEN} characters.",
            )
            continue
        if not name:
            continue
        if name.lower() == TAX_FREE_OTHER.lower():
            add_error(errors, "tax_free_operators", 'The name "Other" is reserved.')
        elif name.lower() in seen:
            add_error(errors, "tax_free_operators", f"{name} is listed twice.")
        seen.add(name.lower())
        names.append(name)
    if len(names) > TAX_FREE_OPERATORS_MAX:
        add_error(errors, "tax_free_operators", f"At most {TAX_FREE_OPERATORS_MAX} operators.")
    return names


def _clean_payments(data: PaymentsInput) -> tuple[dict[str, Any], list[str]]:
    errors: Errors = {}
    if not data.option_a_enabled:
        add_error(errors, "option_a_enabled", "Pay in full (PayPal) stays on.")
    pct = data.deposit_pct
    if isinstance(pct, bool) or not isinstance(pct, int) or not 0 <= pct <= 100:
        add_error(errors, "deposit_pct", "Enter a whole number from 0 to 100.")
    dmin = clean_money(data.deposit_min, "deposit_min", errors)
    full_below = clean_money(data.deposit_full_below, "deposit_full_below", errors)
    limit = clean_money(data.pay_later_limit, "pay_later_limit", errors, positive=True)
    if not data.manual_confirm_enabled:
        for name in ("option_b_enabled", "option_c_enabled"):
            if getattr(data, name):
                add_error(errors, name, "Turn on Manual confirm to use this option.")
    if data.option_b_enabled and dmin is not None and dmin < MIN_DEPOSIT_WHEN_B:
        add_error(
            errors,
            "deposit_min",
            "With deposit + cash on delivery on, the minimum deposit is at least "
            f"{MIN_DEPOSIT_WHEN_B} "
            "(PayPal cannot charge 0).",
        )
    caps = clean_caps(data.cod_caps, "cod_caps", errors)
    limits = {
        "ab_expiry_minutes": _clean_int(
            data.ab_expiry_minutes, "ab_expiry_minutes", AB_EXPIRY_MINUTES, errors
        ),
        "c_expiry_hours": _clean_int(data.c_expiry_hours, "c_expiry_hours", C_EXPIRY_HOURS, errors),
        "max_open_unpaid": _clean_int(
            data.max_open_unpaid, "max_open_unpaid", MAX_OPEN_UNPAID, errors
        ),
        "max_line_qty": _clean_int(data.max_line_qty, "max_line_qty", MAX_LINE_QTY, errors),
        "max_order_units": _clean_int(
            data.max_order_units, "max_order_units", MAX_ORDER_UNITS, errors
        ),
    }
    if data.refused_deposit_default not in RefusedDeposit.values:
        add_error(errors, "refused_deposit_default", "Choose keep or refund.")
    if data.return_window_days is not None:
        limits["return_window_days"] = _clean_int(
            data.return_window_days, "return_window_days", RETURN_WINDOW_DAYS, errors
        )
    tax_free_min = clean_money(data.tax_free_min, "tax_free_min", errors)
    operators = _clean_operators(data.tax_free_operators, errors)
    raise_if(errors)
    values: dict[str, Any] = {
        "tax_free_min": tax_free_min,
        "tax_free_operators": operators,
        "option_a_enabled": True,
        "option_b_enabled": bool(data.option_b_enabled),
        "option_c_enabled": bool(data.option_c_enabled),
        "manual_confirm_enabled": bool(data.manual_confirm_enabled),
        "deposit_pct": pct,
        "deposit_min": dmin,
        "deposit_full_below": full_below,
        "pay_later_limit": limit,
        "purchase_rates_include_vat": bool(data.purchase_rates_include_vat),
        **limits,
        "refused_deposit_default": data.refused_deposit_default,
    }
    return values, caps or []


def update_payments(
    *, actor: Actor | None, loaded_at: datetime, data: PaymentsInput
) -> ShopSettings:
    """Save the Payments page (options, deposit, pay-later, COD CAP list, IVA flag)."""
    require_owner(actor)
    values, caps = _clean_payments(data)
    with transaction.atomic():
        row = lock_settings(actor, loaded_at, "payments_updated_at")
        hooks.fire_payments_guard(values)
        changes = apply_changes(row, values)
        cap_diff = sync_caps(CapKind.COD, caps)
        if changes or cap_diff:
            row.payments_updated_at = timezone.now()
            row.save(update_fields=[*changes, "payments_updated_at"])
            payload: dict[str, Any] = {"changes": changes}
            if cap_diff:
                payload["caps"] = {CapKind.COD: cap_diff}
            log_change(actor, "payments", payload)
            hook_changes = dict(changes)
            if cap_diff:
                hook_changes["cod_caps"] = [cap_diff["removed"], cap_diff["added"]]
            hooks.fire_settings_changed("payments", getattr(actor, "pk", None), hook_changes)
    return row
