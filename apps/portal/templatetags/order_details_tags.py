"""Template tags of the order details edit (plan-022 WP5): the "Edit details" link rule and the
change history for the timeline. The rules live in `apps.orders.details_selectors`."""

from decimal import Decimal
from typing import Any

from django import template

from apps.orders import details_selectors
from apps.portal.orders import texts

register = template.Library()


@register.simple_tag(takes_context=True)
def can_edit_order_details(
    context: template.Context, order: dict[str, Any], paid: Decimal, has_shipment: bool
) -> bool:
    """True when the signed-in staff / owner may open the edit page for this order now. Reads
    the detail page's own data (the staff order view dict, the paid sum, the live shipment), so
    the link costs no extra query."""
    request = context.get("request")
    user = getattr(request, "user", None)
    return details_selectors.access_for(
        order, paid=paid, actor=user, has_shipment=has_shipment
    ).allowed


@register.simple_tag
def order_detail_changes(number: str, timeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The old -> new history of one order, newest first (staff and owner pages only). No query
    when the timeline shows no edit."""
    label = texts.event_label("details_edited")
    if not any(e.get("label") == label for e in timeline):
        return []
    return details_selectors.change_groups(number)
