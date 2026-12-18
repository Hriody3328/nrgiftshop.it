"""Sendcloud numeric parcel status ids (as sent by the webhook) -> our shipment status.

Only a few ids are confirmed from the Sendcloud docs: 11 Delivered, 1000 Ready to send,
1002 Announcement failed, 2000 Cancelled, 3 En route to sorting center, 4 Delivery delayed,
5 Sorted, 6 Not sorted. **The full id list must be confirmed with real keys** in manual check M2
(`GET https://panel.sendcloud.sc/api/v2/parcels/statuses`, which returns `{id, message}`).
Until then every other id is neutral: the code and text are stored, the status stays, no alert.
Add an id here only after it is confirmed.
"""

from .models import ShipmentStatus

IN_TRANSIT_IDS = frozenset({3, 4, 5, 6})
DELIVERED_ID = 11
READY_TO_SEND_ID = 1000
ANNOUNCEMENT_FAILED_ID = 1002
CANCELLED_ID = 2000

_CANCEL_VOIDS = frozenset({ShipmentStatus.LABEL_CREATED, ShipmentStatus.LABEL_PENDING})


def next_status(status_id: int, current: str) -> str | None:
    """The shipment status after this carrier status, or None for "no change" (1000 and every
    unconfirmed id). 2000 voids only a label that was never used; otherwise it is a problem."""
    if status_id in IN_TRANSIT_IDS:
        return ShipmentStatus.IN_TRANSIT
    if status_id == DELIVERED_ID:
        return ShipmentStatus.DELIVERED_BY_CARRIER
    if status_id == ANNOUNCEMENT_FAILED_ID:
        return ShipmentStatus.PROBLEM
    if status_id == CANCELLED_ID:
        return ShipmentStatus.VOIDED if current in _CANCEL_VOIDS else ShipmentStatus.PROBLEM
    return None
