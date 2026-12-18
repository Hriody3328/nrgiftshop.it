"""What fulfilment registers in `orders.hooks` (in `FulfilmentConfig.ready()`)."""

from django.utils.translation import gettext_noop

from apps.orders.errors import Msg, TransitionRefused
from apps.orders.models import DeliveryMethod, Order, OrderEvent

from .mail import tracking_context
from .selectors import has_sendcloud_label, live_shipment


def ship_check(order: Order) -> None:
    """Q6: a Standard (courier) order becomes Shipped only with a live shipment that has a tracking
    number, or a live Sendcloud shipment with a parcel (a label, or a status the webhook moved it
    to). Express and the rest pass."""
    if order.delivery_method != DeliveryMethod.STANDARD:
        return
    shipment = live_shipment(order.pk)
    if shipment is not None and (shipment.tracking_number or has_sendcloud_label(shipment)):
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
