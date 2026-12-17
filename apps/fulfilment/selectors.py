"""Reads for the shipment of an order. Pure reads: nothing here writes."""

from dataclasses import dataclass

from apps.orders.models import Order, OrderStatus

from .carriers import CARRIERS, tracking_url
from .models import Shipment, ShipmentStatus


@dataclass(frozen=True)
class TrackingInfo:
    carrier_code: str
    carrier_name: str
    tracking_number: str
    tracking_url: str  # "" when the carrier has no link


def live_shipment(order_id: int) -> Shipment | None:
    """The one non-voided shipment of the order, or None."""
    return Shipment.objects.filter(order_id=order_id).exclude(status=ShipmentStatus.VOIDED).first()


def link_for(shipment: Shipment) -> str:
    """The stored link, else the one the carrier table builds."""
    return shipment.tracking_url or tracking_url(shipment.carrier_code, shipment.tracking_number)


def name_for(shipment: Shipment) -> str:
    if shipment.carrier_name:
        return shipment.carrier_name
    info = CARRIERS.get(shipment.carrier_code)
    return info.name if info else ""


def tracking_info(shipment: Shipment) -> TrackingInfo:
    return TrackingInfo(
        carrier_code=shipment.carrier_code,
        carrier_name=name_for(shipment),
        tracking_number=shipment.tracking_number,
        tracking_url=link_for(shipment),
    )


def tracking_for_customer(order: Order) -> TrackingInfo | None:
    """What the customer may see: only while Shipped or Delivered, only with a live shipment that
    has a tracking number."""
    if order.status not in (OrderStatus.SHIPPED, OrderStatus.DELIVERED):
        return None
    shipment = live_shipment(order.pk)
    if shipment is None or not shipment.tracking_number:
        return None
    return tracking_info(shipment)
