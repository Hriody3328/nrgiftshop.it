"""Manual tracking: ship a Standard order with a carrier and a number, or replace a wrong number.

Lock order (V25): 1 the Order row, 1b this order's Shipment rows, then whatever `lifecycle.ship`
takes. Every refusal inside `lifecycle.ship` rolls the new shipment back (same transaction).
"""

import re

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import User
from apps.orders import emails
from apps.orders.errors import Msg, StaleOrder, TransitionRefused, ValidationFailed
from apps.orders.models import DeliveryMethod, Order, OrderStatus
from apps.orders.services import lifecycle
from apps.orders.services._common import (
    Actor,
    add_event,
    forbid_own_order,
    fresh_actor,
    lock_order,
    log,
)

from ..carriers import CARRIERS, tracking_url
from ..mail import tracking_context
from ..models import Shipment, ShipmentSource, ShipmentStatus
from ..selectors import has_sendcloud_label

TRACKING_RE = re.compile(r"^[A-Za-z0-9-]{4,40}$")


def _lock_shipments(order_id: int) -> list[Shipment]:
    return list(Shipment.objects.select_for_update().filter(order_id=order_id).order_by("id"))


def _clean(carrier: str, tracking_number: str) -> tuple[str, str]:
    """(carrier key, upper-cased number); ValidationFailed names the bad field."""
    errors: dict[str, list[str]] = {}
    key = (carrier or "").strip().lower()
    number = (tracking_number or "").strip()
    if key not in CARRIERS:
        errors["carrier"] = [Msg(gettext_noop("Choose a carrier."))]
    if not TRACKING_RE.match(number):
        errors["tracking_number"] = [
            Msg(gettext_noop("Enter a tracking number of 4 to 40 letters, digits or dashes."))
        ]
    if errors:
        raise ValidationFailed(errors=errors)
    return key, number.upper()


def _live(shipments: list[Shipment]) -> Shipment | None:
    return next((s for s in shipments if s.status != ShipmentStatus.VOIDED), None)


def _create_manual(order: Order, who: Actor, carrier: str, number: str) -> Shipment:
    try:
        with transaction.atomic():
            return Shipment.objects.create(
                order=order,
                source=ShipmentSource.MANUAL,
                status=ShipmentStatus.IN_TRANSIT,
                carrier_code=carrier,
                carrier_name=CARRIERS[carrier].name,
                tracking_number=number,
                tracking_url=tracking_url(carrier, number),
                created_by=who if isinstance(who, User) else None,
            )
    except IntegrityError:  # ful_one_live: a double tap that slipped past the lock
        raise TransitionRefused(Msg(gettext_noop("This order already has a shipment."))) from None


def ship_order(
    order_id: int, *, actor: Actor, carrier: str = "", tracking_number: str = ""
) -> Shipment | None:
    """Confirmed -> Shipped. Standard: a carrier and a tracking number are required and a manual
    shipment is stored (unless a live Sendcloud shipment with a parcel exists: it is returned and
    the form values are ignored); Express: no shipment row; Pickup is refused (Ready is another
    action)."""
    with transaction.atomic():
        locked = lock_order(order_id)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        shipments = _lock_shipments(locked.pk)
        method = locked.delivery_method
        if method == DeliveryMethod.PICKUP or method is None:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        shipment: Shipment | None = None
        if method == DeliveryMethod.STANDARD:
            live = _live(shipments)
            if live is not None and has_sendcloud_label(live):
                # The Sendcloud label is the shipment: no manual carrier or number, no new row.
                if locked.status != OrderStatus.CONFIRMED:
                    raise TransitionRefused(Msg(gettext_noop("This order cannot be shipped now.")))
                lifecycle.ship(locked, actor=who)
                if live.status == ShipmentStatus.LABEL_CREATED:
                    # Handed over with the order: a later "cancelled" from the carrier is then a
                    # problem to settle, not a void that would leave the Shipped order bare.
                    live.status = ShipmentStatus.IN_TRANSIT
                    live.save(update_fields=["status"])
                return live
            key, number = _clean(carrier, tracking_number)
            if locked.status != OrderStatus.CONFIRMED or live is not None:
                raise TransitionRefused(Msg(gettext_noop("This order cannot be shipped now.")))
            shipment = _create_manual(locked, who, key, number)
        lifecycle.ship(locked, actor=who)
        if shipment is not None:
            log(
                who,
                "shipment.created",
                locked,
                {"source": shipment.source, "carrier": shipment.carrier_code},
            )
        return shipment


def replace_tracking(
    order_id: int,
    *,
    actor: Actor,
    carrier: str,
    tracking_number: str,
    reason: str,
    expected_shipment_id: int,
) -> tuple[Shipment, bool]:
    """Shipped only: void the live shipment, add a manual one, mail the customer the new number.
    Returns `(shipment, changed)`. Idempotent: when the live shipment already has this carrier and
    number it is returned with `changed=False`, no write and no mail (a double tap).
    A Shipped order with no live shipment (a carrier cancel can leave none) just gets the manual
    one. `expected_shipment_id` is the shipment the screen showed, or 0 when it showed none; any
    other value that is no longer the live one raises `StaleOrder`."""
    text = (reason or "").strip()
    if not text:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
    key, number = _clean(carrier, tracking_number)
    with transaction.atomic():
        locked = lock_order(order_id)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        shipments = _lock_shipments(locked.pk)
        old = _live(shipments)
        if locked.status != OrderStatus.SHIPPED or (
            old is None and locked.delivery_method != DeliveryMethod.STANDARD
        ):
            raise TransitionRefused(Msg(gettext_noop("The tracking number cannot be changed now.")))
        if old is not None and old.carrier_code == key and old.tracking_number == number:
            return old, False
        if (old.pk if old is not None else 0) != (expected_shipment_id or 0):
            raise StaleOrder()
        if old is not None:
            old.status = ShipmentStatus.VOIDED
            old.voided_at = timezone.now()
            old.voided_by = who if isinstance(who, User) else None
            old.void_reason = text[:200]
            old.save(update_fields=["status", "voided_at", "voided_by", "void_reason"])
        new = _create_manual(locked, who, key, number)
        add_event(locked, "tracking_replaced", actor=who, reason=text, data={"carrier": key})
        log(who, "shipment.retracked", locked, {"source": new.source, "carrier": key})
        emails.queue_customer_mail(
            locked,
            "order_tracking",
            {
                "number": locked.number,
                "name": locked.name,
                **tracking_context(new),
            },
            f"order-{locked.pk}-tracking-{new.pk}",
        )
        return new, True
