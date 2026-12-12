"""Shipping page (owner only): free-shipping threshold, the three methods, the Express CAP list."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts.actors import Actor

from .. import hooks
from ..models import CapKind, ShippingCode, ShippingMethod, ShopSettings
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


@dataclass(frozen=True)
class MethodInput:
    name_it: str
    name_en: str
    fee: Decimal | int | str
    active: bool
    cutoff_time: time | None = None


def _clean_methods(methods: Mapping[str, MethodInput], errors: Errors) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for code, m in methods.items():
        if code not in ShippingCode.values:
            add_error(errors, "methods", f"Unknown shipping method: {code}")
            continue
        sub: Errors = {}
        fee = clean_money(m.fee, "fee", sub)
        name_it = clean_text(m.name_it, "name_it", sub, max_len=60, required=True)
        name_en = clean_text(m.name_en, "name_en", sub, max_len=60)
        if m.cutoff_time is not None and code != ShippingCode.EXPRESS:
            add_error(sub, "cutoff_time", "Only Express has a cut-off time.")
        for field, messages in sub.items():
            errors.setdefault(f"{code}.{field}", []).extend(messages)
        out[code] = {
            "name_it": name_it,
            "name_en": name_en,
            "fee": fee,
            "active": bool(m.active),
            "cutoff_time": m.cutoff_time,
        }
    return out


def update_shipping(
    *,
    actor: Actor | None,
    loaded_at: datetime,
    free_shipping_threshold: Decimal | int | str | None,
    methods: Mapping[str, MethodInput],
    express_caps: str | list[str],
) -> ShopSettings:
    """Save the Shipping page. Error keys: `<code>.<field>`, `express_caps`, `methods`."""
    require_owner(actor)
    errors: Errors = {}
    threshold = clean_money(
        free_shipping_threshold, "free_shipping_threshold", errors, positive=True, nullable=True
    )
    cleaned = _clean_methods(methods, errors)
    caps = clean_caps(express_caps, "express_caps", errors)
    raise_if(errors)
    caps = caps or []
    with transaction.atomic():
        row = lock_settings(actor, loaded_at, "shipping_updated_at")
        rows = {m.code: m for m in ShippingMethod.objects.select_for_update().order_by("id")}
        unknown = set(cleaned) - set(rows)
        if unknown:
            raise_if({"methods": [f"Missing shipping method: {c}" for c in sorted(unknown)]})
        active = {
            code: cleaned[code]["active"] if code in cleaned else m.active
            for code, m in rows.items()
        }
        # A6: customers must always have a way to receive an order.
        if not (active.get("standard") or active.get("pickup")):
            if not active.get("express"):
                raise_if({"methods": ["Turn on at least one shipping method."]})
            if not caps:
                raise_if({"express_caps": ["Express is the only method on: add at least one CAP."]})
        changes = apply_changes(row, {"free_shipping_threshold": threshold})
        method_changes: dict[str, dict[str, list[Any]]] = {}
        for code, values in cleaned.items():
            method = rows[code]
            diff = apply_changes(method, values)
            if diff:
                method.updated_at = timezone.now()
                method.save(update_fields=[*diff, "updated_at"])
                method_changes[code] = diff
        cap_diff = sync_caps(CapKind.EXPRESS, caps)
        if changes or method_changes or cap_diff:
            row.shipping_updated_at = timezone.now()
            row.save(update_fields=[*changes, "shipping_updated_at"])
            payload: dict[str, Any] = {"changes": changes}
            if method_changes:
                payload["methods"] = method_changes
            if cap_diff:
                payload["caps"] = {CapKind.EXPRESS: cap_diff}
            log_change(actor, "shipping", payload)
            hook_changes = dict(changes)
            for code, diff in method_changes.items():
                hook_changes.update({f"{code}.{f}": v for f, v in diff.items()})
            if cap_diff:
                hook_changes["express_caps"] = [cap_diff["removed"], cap_diff["added"]]
            hooks.fire_settings_changed("shipping", getattr(actor, "pk", None), hook_changes)
    return row
