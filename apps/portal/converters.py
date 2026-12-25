"""URL path converters shared by the portal route modules."""

from django.urls import register_converter

OWNER_ACTIONS = (
    "switch-to-c",
    "reset-pin",
    "abort-cancel",
    "remove-verified",
    "cancel",
    "approve-cancel",
    "refuse",
)


class OrderNumberConverter:
    """`NR-2000-000001`: anything else does not match, so the URL resolves to a 404.

    The number part is at least six digits: one global sequence that is never reset
    (`orders/models.py`), same rule as `payments/forms.ORDER_NUMBER`."""

    regex = r"NR-\d{4}-\d{6,}"

    def to_python(self, value: str) -> str:
        return value

    def to_url(self, value: str) -> str:
        return value


class ReturnNumberConverter(OrderNumberConverter):
    """`RES-2000-000001` (its own sequence, like the order numbers)."""

    regex = r"RES-\d{4}-\d{6,}"


class OwnerActionConverter:
    """One of the owner-only order actions; an unknown action is a 404 at resolution."""

    regex = "|".join(OWNER_ACTIONS)

    def to_python(self, value: str) -> str:
        return value

    def to_url(self, value: str) -> str:
        return value


register_converter(OrderNumberConverter, "order_number")
register_converter(OwnerActionConverter, "owner_action")
register_converter(ReturnNumberConverter, "return_number")
