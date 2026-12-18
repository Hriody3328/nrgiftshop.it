"""Reads for the shipment of an order. Pure reads: nothing here writes."""

from dataclasses import dataclass
from typing import Any

from django.db.models import OuterRef, QuerySet, Subquery

from apps.orders.models import DeliveryMethod, Order, OrderStatus
from apps.shop.models import ShippingMethod
from integrations.sendcloud import is_configured

from .carriers import CARRIERS, tracking_url
from .models import Shipment, ShipmentSource, ShipmentStatus
from .services.purge import label_retention_over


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


def has_sendcloud_label(shipment: Shipment) -> bool:
    """A live Sendcloud shipment that already has a parcel: the label (or a carrier status the
    webhook moved it to) is the shipment, so the order ships without a manual number."""
    return (
        shipment.source == ShipmentSource.SENDCLOUD
        and shipment.status
        not in (ShipmentStatus.VOIDED, ShipmentStatus.LABEL_PENDING, ShipmentStatus.PROBLEM)
        and shipment.sendcloud_parcel_id is not None
    )


def with_shipment(qs: QuerySet[Order]) -> QuerySet[Order]:
    """Annotate `ship_status` and `ship_tracking` from the live shipment (None / None without
    one): two Subqueries, no extra query per row."""
    live = Shipment.objects.filter(order_id=OuterRef("pk")).exclude(status=ShipmentStatus.VOIDED)
    return qs.annotate(
        ship_status=Subquery(live.values("status")[:1]),
        ship_tracking=Subquery(live.values("tracking_number")[:1]),
    )


def carrier_delivered_ids() -> QuerySet[Any, int]:
    """Ids of the orders still Shipped whose live shipment the carrier reports as delivered (the
    "Carrier delivered" filter). Never marks anything Delivered."""
    return Shipment.objects.filter(
        status=ShipmentStatus.DELIVERED_BY_CARRIER, order__status=OrderStatus.SHIPPED
    ).values_list("order_id", flat=True)


def label_printable(shipment: Shipment) -> bool:
    """Whether "Print label" is offered: the label PDF route would answer 200, not 404 (a parcel
    exists, the shipment is not pending / voided, the order is within label retention)."""
    return (
        shipment.source == ShipmentSource.SENDCLOUD
        and shipment.status not in (ShipmentStatus.VOIDED, ShipmentStatus.LABEL_PENDING)
        and shipment.sendcloud_parcel_id is not None
        and not label_retention_over(shipment.order_id)
    )


def labels_available(order: Order) -> bool:
    """Whether the "Create label" UI is offered: Sendcloud is configured, the Standard method is
    carried by Sendcloud, and the order is a Confirmed standard one. The caller has already
    checked that the order has no live shipment (it loaded it for the page)."""
    if (
        order.status != OrderStatus.CONFIRMED
        or order.delivery_method != DeliveryMethod.STANDARD
        or not is_configured()
    ):
        return False
    return ShippingMethod.objects.filter(code="standard", carrier="sendcloud").exists()


__all__ = [
    "TrackingInfo",
    "carrier_delivered_ids",
    "has_sendcloud_label",
    "label_printable",
    "labels_available",
    "link_for",
    "live_shipment",
    "name_for",
    "tracking_for_customer",
    "tracking_info",
    "with_shipment",
]
