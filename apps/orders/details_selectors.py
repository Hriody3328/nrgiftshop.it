"""Reads for the order details edit (plan-022 WP4): which fields may be edited, the stale stamp
and the change history. Pure rules first, then the queries; no writes."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from apps.accounts.actors import is_owner, is_portal_user

from . import hooks
from .errors import TransitionRefused
from .models import (
    DETAIL_FIELDS,
    Channel,
    DeliveryMethod,
    Order,
    OrderDetailChange,
    OrderStatus,
)
from .selectors import balance

CONTACT_FIELDS = ("name", "phone")
# After payment staff keep the contact and the delivery note; every other address field is the
# owner's alone (Q5, 2026-12-24).
STAFF_PAID_FIELDS = ("name", "phone", "addr_notes")
EDITABLE_STATUSES = (OrderStatus.NEW, OrderStatus.CONFIRMED)

# Field -> (English label, Italian label for the customer mail). The portal is English-only (D0012).
FIELD_LABELS: dict[str, tuple[str, str]] = {
    "name": ("Name", "Nome"),
    "phone": ("Phone", "Telefono"),
    "addr_recipient": ("Recipient", "Destinatario"),
    "addr_street": ("Street", "Indirizzo"),
    "addr_cap": ("CAP", "CAP"),
    "addr_city": ("City", "Città"),
    "addr_province": ("Province", "Provincia"),
    "addr_phone": ("Delivery phone", "Telefono per la consegna"),
    "addr_notes": ("Delivery note", "Note per la consegna"),
}


def label_of(field: str) -> str:
    return FIELD_LABELS[field][0]


def editable_fields(
    *, channel: str, status: str, delivery_method: str | None, owner: bool, paid: bool
) -> frozenset[str]:
    """The fields an order allows, for this kind of actor. Empty: no edit. Pure: the caller
    passes whether the actor is the owner and whether money is on the order."""
    if channel != Channel.ONLINE:
        return frozenset()
    if status in EDITABLE_STATUSES:
        base = (
            set(CONTACT_FIELDS) if delivery_method == DeliveryMethod.PICKUP else set(DETAIL_FIELDS)
        )
    elif status == OrderStatus.READY_FOR_PICKUP:
        base = set(CONTACT_FIELDS)
    else:
        return frozenset()
    if paid and not owner:
        base &= set(STAFF_PAID_FIELDS)
    return frozenset(base)


@dataclass(frozen=True)
class EditAccess:
    fields: frozenset[str]
    paid: bool

    @property
    def allowed(self) -> bool:
        return bool(self.fields)


def _own_order(user_id: int | None, email: str | None, actor: Any) -> bool:
    mine = user_id is not None and user_id == getattr(actor, "pk", None)
    order_email = (email or "").strip().lower()
    return mine or (
        bool(order_email) and order_email == (getattr(actor, "email", "") or "").strip().lower()
    )


def access_for(
    row: Mapping[str, Any], *, paid: Decimal | None, actor: Any, has_shipment: bool | None = None
) -> EditAccess:
    """What `actor` may edit on the order described by `row` (a dict with id, channel, status,
    delivery_method, user_id, email: the staff order view has them). `paid` is the money on the
    order (None: ask the ledger, only when the status allows an edit). `has_shipment` None asks
    the fulfilment hook. Display only: `edit_details` re-checks everything under the order lock.
    Not allowed for a customer, the actor's own order or an order with a shipment."""
    if not is_portal_user(actor) or _own_order(row.get("user_id"), row.get("email"), actor):
        return EditAccess(frozenset(), False)

    def fields(is_paid: bool) -> frozenset[str]:
        return editable_fields(
            channel=row["channel"],
            status=row["status"],
            delivery_method=row.get("delivery_method"),
            owner=is_owner(actor),
            paid=is_paid,
        )

    if not fields(False):  # no edit in this status or channel, whoever pays
        return EditAccess(frozenset(), False)
    if paid is None:
        paid = balance(Order(pk=row["id"], total=row.get("total", 0))).paid
    allowed = fields(paid > 0)
    if allowed:
        if has_shipment is None:
            try:
                hooks.fire_details_edit_check(Order(pk=row["id"]))
            except TransitionRefused:
                allowed = frozenset()
        elif has_shipment:
            allowed = frozenset()
    return EditAccess(allowed, paid > 0)


def edit_access(order: Order, actor: Any) -> EditAccess:
    """`access_for` for a loaded order (the edit page and the link rule)."""
    row = {
        "id": order.pk,
        "channel": order.channel,
        "status": order.status,
        "delivery_method": order.delivery_method,
        "user_id": order.user_id,
        "email": order.email,
        "total": order.total,
    }
    return access_for(row, paid=None, actor=actor)


def can_edit_details(order: Order, actor: Any) -> bool:
    return edit_access(order, actor).allowed


def details_version(order_id: int) -> int:
    """The stale stamp: how many change rows the order has. Any edit raises it."""
    return OrderDetailChange.objects.filter(order_id=order_id).count()


def change_groups(number: str) -> list[dict[str, Any]]:
    """The edit history for staff: one group per edit (same timestamp as its timeline event),
    newest first, with the old -> new value of each field."""
    groups: dict[Any, dict[str, Any]] = {}
    for row in OrderDetailChange.objects.filter(order__number=number).order_by("at", "id"):
        group = groups.setdefault(row.at, {"at": row.at, "rows": []})
        group["rows"].append(
            {
                "field": row.field,
                "label": label_of(row.field),
                "old": row.old,
                "new": row.new,
            }
        )
    out = list(groups.values())
    for group in out:
        group["labels"] = ", ".join(r["label"] for r in group["rows"])
    out.reverse()
    return out
