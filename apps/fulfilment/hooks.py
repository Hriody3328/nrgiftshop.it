"""What fulfilment registers in `orders.hooks` (in `FulfilmentConfig.ready()`)."""

from django.utils.translation import gettext_noop

from apps.orders.errors import Msg, TransitionRefused
from apps.orders.models import DeliveryMethod, Order, OrderEvent

from .mail import tracking_context
from .models import ShipmentSource, ShipmentStatus
from .selectors import live_shipment


def ship_check(order: Order) -> None:
    """Q6: a Standard (courier) order becomes Shipped only with a live shipment that has a tracking
    number, or a live Sendcloud label (Build B). Express and the rest pass."""
    if order.delivery_method != DeliveryMethod.STANDARD:
        return
    shipment = live_shipment(order.pk)
    has_label = (
        shipment is not None
        and shipment.source == ShipmentSource.SENDCLOUD
        and shipment.status == ShipmentStatus.LABEL_CREATED
    )
    if shipment is not None and (shipment.tracking_number or has_label):
        return
    raise TransitionRefused(
        Msg(gettext_noop("A standard order needs a carrier and a tracking number to ship."))
    )


def shipped_extras(order: Order, event: OrderEvent) -> dict[str, str]:
    """Carrier name, number and link for the "shipped" mail (empty when there is none)."""
    if event.type != "shipped":
        return {}
    shipment = live_shipment(order.pk)
    if shipment is None:
        return {}
    return tracking_context(shipment)
