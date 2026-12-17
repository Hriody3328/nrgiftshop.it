"""Mail context for tracking data (strings only, as `orders.hooks.MailExtras` requires)."""

from .models import Shipment
from .selectors import tracking_info


def tracking_context(shipment: Shipment) -> dict[str, str]:
    info = tracking_info(shipment)
    return {
        "carrier_name": info.carrier_name,
        "tracking_number": info.tracking_number,
        "tracking_url": info.tracking_url,
    }
