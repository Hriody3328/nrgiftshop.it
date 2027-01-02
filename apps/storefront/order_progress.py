"""The four steps a customer sees on the order page: received, confirmed, on its way, delivered.

Presentation only: the order's status decides which steps are done, the customer timeline gives
their dates. An order that ended another way (cancelled, expired, refused, ...) has no steps: the
status chip and the timeline tell what happened.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.utils.translation import gettext

REACHED = {  # order status -> steps done
    "new": 1,
    "confirmed": 2,
    "shipped": 3,
    "ready_for_pickup": 3,
    "delivered": 4,
    "partially_returned": 4,
    "returned": 4,
}


@dataclass(frozen=True)
class Step:
    label: str
    done: bool
    current: bool  # the last step reached
    at: datetime | None


def progress_steps(
    status: str, delivery_method: str, timeline: Sequence[dict[str, Any]]
) -> list[Step]:
    reached = REACHED.get(status)
    if reached is None:
        return []
    pickup = delivery_method == "pickup"
    steps = (
        ("Received", ("placed",)),
        ("Confirmed", ("confirmed", "auto_confirmed")),
        ("Ready for pickup", ("ready_for_pickup",)) if pickup else ("Shipped", ("shipped",)),
        ("Delivered", ("delivered",)),
    )
    first: dict[str, datetime] = {}
    for event in timeline:
        first.setdefault(event["type"], event["at"])
    return [
        Step(
            label=gettext(label),
            done=i <= reached,
            current=i == reached,
            at=next((first[t] for t in types if t in first), None) if i <= reached else None,
        )
        for i, (label, types) in enumerate(steps, start=1)
    ]
