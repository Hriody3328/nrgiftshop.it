"""Parsing of the two JSON bodies the payment endpoints accept (plan-006 S1, T01).

Only what the server needs from the browser is read: `order_number` and `purpose` on create,
the PayPal order id (from the URL) on capture. Any other key, a non-object, bad JSON or a body
over 2 KB is refused. No amount, status or capture id is ever read from a request.
"""

import json
import re
from typing import Any

from django import forms

from .models import AttemptPurpose

MAX_BODY_BYTES = 2048
ORDER_NUMBER = re.compile(r"^NR-\d{4}-\d{6,}$")
PAYPAL_ORDER_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


class BadRequest(Exception):
    """The request body is not acceptable. Carries no request data."""


def read_json_object(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BODY_BYTES:
        raise BadRequest
    try:
        data = json.loads(raw)
    except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError
        raise BadRequest from exc
    if not isinstance(data, dict):
        raise BadRequest
    return data


class CreateAttemptForm(forms.Form):
    order_number = forms.CharField(max_length=40, strip=True)
    purpose = forms.ChoiceField(choices=[(v, v) for v in AttemptPurpose.values])

    def clean_order_number(self) -> str:
        number: str = self.cleaned_data["order_number"].strip().upper()
        if not ORDER_NUMBER.match(number):
            raise forms.ValidationError("invalid")
        return number


def parse_create(raw: bytes) -> tuple[str, str]:
    """(order number, purpose) from the body, or `BadRequest`. Both must be plain strings and
    nothing else may be present."""
    data = read_json_object(raw)
    if set(data) != {"order_number", "purpose"}:
        raise BadRequest
    if not all(isinstance(v, str) for v in data.values()):
        raise BadRequest
    form = CreateAttemptForm(data)
    if not form.is_valid():
        raise BadRequest
    return form.cleaned_data["order_number"], form.cleaned_data["purpose"]


def valid_paypal_order_id(value: str) -> bool:
    return bool(PAYPAL_ORDER_ID.match(value))
