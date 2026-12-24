"""Payments-save guard (plan-022 R1-1): turning Manual confirm off is refused while B / C
orders still wait for a manual confirm. Registered on the shop hook in `OrdersConfig.ready`."""

from typing import Any

from apps.shop.errors import ValidationFailed

from ..models import Order
from ..selectors import bc_waiting_q


def guard_manual_confirm_off(new_values: dict[str, Any]) -> None:
    """Runs under the settings row lock. `place_order` takes FOR SHARE on that row for B / C
    (R1-2), so every committed B / C order is visible to this count."""
    if new_values.get("manual_confirm_enabled", True):
        return
    count = Order.objects.filter(bc_waiting_q()).count()
    if count:
        noun = "order" if count == 1 else "orders"
        raise ValidationFailed(
            errors={
                "manual_confirm_enabled": [
                    f"{count} deposit or pay-later {noun} still wait for confirmation. "
                    "Confirm, cancel or let them expire first."
                ]
            }
        )
