"""Cart forms (plan-005 B3). Only these four fields are ever read: prices come from the pricing
engine, never from the request. Bounds (qty 1..99, note length) are enforced by the cart service,
so a bad value ends up as ValidationFailed -> 422 in one place."""

from collections.abc import Mapping
from typing import Any

from django import forms

# The only keys a JSON body may carry (any other key, e.g. `price`, is a 400).
JSON_KEYS = frozenset({"variant_id", "qty", "gift_note", "gift_wrap"})


class JsonBodyError(ValueError):
    """The JSON body is not an object with exactly the allowed keys."""


def check_json_keys(payload: Any) -> Mapping[str, Any]:
    if not isinstance(payload, dict) or not set(payload) <= JSON_KEYS:
        raise JsonBodyError("unexpected body")
    return payload


class CartItemForm(forms.Form):
    """Add / update one line. `qty` defaults to 1 when absent unless `qty_required`."""

    variant_id = forms.IntegerField(min_value=1)
    qty = forms.IntegerField(required=False)
    gift_note = forms.CharField(required=False, strip=True)
    gift_wrap = forms.BooleanField(required=False)

    def __init__(self, *args: Any, qty_required: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["qty"].required = qty_required

    def clean_qty(self) -> int:
        value = self.cleaned_data.get("qty")
        return 1 if value is None else int(value)

    def has(self, name: str) -> bool:
        """True when the field was sent at all (an unchecked checkbox is simply absent)."""
        return name in self.data
