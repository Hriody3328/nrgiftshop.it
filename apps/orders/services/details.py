"""Edit the contact and delivery details of an online order after placement (plan-022 WP4).

Only name, phone and the address snapshot change; the email, the items and the money never do
(cancel or return instead). Order of work, all inside one transaction:

    lock_order -> fresh_actor -> own-order guard -> status / channel -> fulfilment hook
    -> clean the values -> identical resubmit? (success, nothing written) -> stale stamp
    -> who may change which field -> address + CAP rule -> save -> event -> change rows
    -> log -> alert

The customer mail ("your delivery details were changed") is queued by `emails.on_event` for the
`details_edited` event. The event and the activity log carry field names only: the values live in
`OrderDetailChange`, which the privacy erase blanks.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_noop

from apps.accounts.actors import is_owner
from apps.accounts.models import User
from apps.core.validators import clean_line, normalize_cap, normalize_province

from .. import hooks, rules
from ..details_selectors import EDITABLE_STATUSES, editable_fields, label_of
from ..details_selectors import details_version as current_version
from ..emails import portal_order_url
from ..errors import (
    Msg,
    PermissionDeniedError,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from ..models import DETAIL_FIELDS, Channel, Order, OrderDetailChange, OrderStatus
from ..selectors import balance, settings_snapshot
from ._common import (
    Actor,
    add_event,
    alert_owners,
    forbid_own_order,
    fresh_actor,
    lock_order,
    log,
)
from .placement import Address, _check_address

LIMITS = {
    "name": 150,
    "phone": 30,
    "addr_recipient": 150,
    "addr_street": 150,
    "addr_cap": 5,
    "addr_city": 80,
    "addr_province": 2,
    "addr_phone": 30,
    "addr_notes": 300,
}
ADDRESS_CORE = ("addr_street", "addr_cap", "addr_city", "addr_province")
# `_check_address` reports a field name of its own; the portal form names them like the model.
_ERROR_FIELD = {"address": "addr_street", "province": "addr_province"}


@dataclass(frozen=True)
class DetailsResult:
    order: Order
    changed: tuple[str, ...] = ()  # model field names, in DETAIL_FIELDS order; empty = no change


def _fields(order: Order, *, owner: bool, paid: bool) -> frozenset[str]:
    return editable_fields(
        channel=order.channel,
        status=order.status,
        delivery_method=order.delivery_method,
        owner=owner,
        paid=paid,
    )


def _bad(field: str, text: str) -> ValidationFailed:
    return ValidationFailed(errors={field: [Msg(text)]})


def _clean(values: Mapping[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    errors: dict[str, list[str]] = {}
    for field, raw in values.items():
        if field not in DETAIL_FIELDS:  # the email, the money, the method...
            errors[field] = [Msg(gettext_noop("This detail cannot be changed."))]
            continue
        try:
            cleaned[field] = _normalised(field, clean_line(raw, LIMITS[field]))
        except ValidationError:
            errors[field] = [Msg(gettext_noop("This text is too long."))]
    if "name" in cleaned and not cleaned["name"]:
        errors["name"] = [Msg(gettext_noop("Enter a name."))]
    if errors:
        raise ValidationFailed(errors=errors)
    return cleaned


def _normalised(field: str, text: str) -> str:
    """Province upper-cased, CAP stripped; a malformed value stays as typed so the address check
    reports it under the street field like before."""
    try:
        if field == "addr_province" and text:
            return normalize_province(text)
        if field == "addr_cap" and text:
            return normalize_cap(text)
    except ValidationError:
        pass
    return text


def _stored(order: Order, field: str) -> str:
    """The stored value normalised like a submitted one, so a stored "Mario  Rossi" or "fi" is not
    a change when the submitted text is the same."""
    raw = getattr(order, field) or ""
    return _normalised(field, " ".join(raw.split()))


def _check_cap_rule(order: Order, cap: str) -> None:
    """The new CAP must stay inside the delivery rules of the order's method: Express needs the
    CAP in `express_caps` and, for a pay-later option (B / C), also in `cod_caps`."""
    if order.delivery_method != "express":
        return
    snapshot = settings_snapshot()
    outside = cap not in snapshot.express_caps
    if not outside and order.payment_option in ("B", "C"):
        outside = rules.delivery_reason("express", cap, snapshot) is not None
    if outside:
        raise _bad(
            "addr_cap",
            gettext_noop("This CAP is outside the delivery area of this order's delivery method."),
        )


def edit_details(
    order: Order | int,
    *,
    actor: Actor,
    values: Mapping[str, str],
    details_version: int,
) -> DetailsResult:
    """Apply `values` (model field -> text) to the order. Raises PermissionDeniedError (not
    staff / owner, own order, address of a paid order for staff), TransitionRefused (store order,
    wrong status, a shipment exists), ValidationFailed (field errors), StaleOrder (someone
    changed the details since the form was loaded). Submitting the stored values again is a
    success that writes nothing."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        if locked.channel != Channel.ONLINE or locked.status not in (
            *EDITABLE_STATUSES,
            OrderStatus.READY_FOR_PICKUP,
        ):
            raise TransitionRefused(
                Msg(gettext_noop("The details of this order can't be changed."))
            )
        hooks.fire_details_edit_check(locked)
        cleaned = _clean(values)
        changed = [f for f in DETAIL_FIELDS if f in cleaned and cleaned[f] != _stored(locked, f)]
        if not changed:
            return DetailsResult(locked)
        if details_version != current_version(locked.pk):
            raise StaleOrder(Msg(gettext_noop("The details changed since you opened this page.")))
        paid = balance(locked).paid > 0
        allowed = _fields(locked, owner=is_owner(who), paid=paid)
        denied = [f for f in changed if f not in allowed]
        if denied:
            full = _fields(locked, owner=True, paid=paid)
            if all(f in full for f in denied):
                raise PermissionDeniedError(
                    Msg(
                        gettext_noop(
                            "Once an order is paid, only the owner can change its address."
                        )
                    )
                )
            raise TransitionRefused(
                Msg(gettext_noop("The details of this order can't be changed."))
            )
        merged = {f: cleaned.get(f, getattr(locked, f)) for f in DETAIL_FIELDS}
        if any(f in changed for f in ADDRESS_CORE):
            try:
                _check_address(
                    Address(
                        street=merged["addr_street"],
                        cap=merged["addr_cap"],
                        city=merged["addr_city"],
                        province=merged["addr_province"],
                    )
                )
            except ValidationFailed as exc:
                raise ValidationFailed(
                    errors={_ERROR_FIELD.get(k, k): v for k, v in exc.errors.items()}
                ) from None
        if "addr_cap" in changed:
            _check_cap_rule(locked, merged["addr_cap"])
        old = {f: getattr(locked, f) for f in changed}
        for f in changed:
            setattr(locked, f, cleaned[f])
        locked.save(update_fields=changed)
        event = add_event(locked, "details_edited", actor=who, data={"fields": changed})
        OrderDetailChange.objects.bulk_create(
            [
                OrderDetailChange(
                    order=locked,
                    field=f,
                    old=old[f],
                    new=cleaned[f],
                    user=who if isinstance(who, User) else None,
                    at=event.at,
                )
                for f in changed
            ]
        )
        log(who, "order.details_edited", locked, {"fields": changed})
        if paid:
            names = ", ".join(label_of(f) for f in changed)
            alert_owners(
                f"details:{locked.pk}:{event.pk}",
                "Delivery details changed",
                f"Order {locked.number} was paid and its details changed: {names}.",
                url=portal_order_url(locked),
            )
        return DetailsResult(locked, tuple(changed))
