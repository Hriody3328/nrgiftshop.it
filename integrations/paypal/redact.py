"""Strip personal data from PayPal payloads before they are logged or stored (S20, T44)."""

import re
from typing import Any

REDACTED = "[redacted]"

# Whole sub-trees that only hold personal data.
# Dispute payloads (buyer / seller messages, evidence, notes) are free text full of personal data.
_DROP_KEYS = frozenset(
    {
        "payer",
        "payer_info",
        "shipping",
        "shipping_address",
        "billing_address",
        "buyer",
        "seller",
        "messages",
        "evidences",
        "supporting_info",
        "notes",
    }
)
# Keys that are personal wherever they appear.
_PII_KEYS = frozenset(
    {
        "email",
        "email_address",
        "given_name",
        "surname",
        "full_name",
        "phone",
        "phone_number",
        "national_number",
        "country_code_phone",
        "address",
        "address_line_1",
        "address_line_2",
        "admin_area_1",
        "admin_area_2",
        "postal_code",
        "payer_id",
        "account_id",
        "birth_date",
        "tax_id",
    }
)
# What survives inside payment_source.<method>.
_SOURCE_SAFE = frozenset({"account_status", "brand", "last_digits", "type"})
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


# An error / event constant ("UNPROCESSABLE_ENTITY", "PAYMENT.CAPTURE.COMPLETED") is not a person.
_CONSTANT_RE = re.compile(r"[A-Z][A-Z0-9_.]*")


def _is_blank(value: Any) -> bool:
    """A `name` that is NOT personal: empty, not text, or an upper-case constant."""
    if not isinstance(value, str | dict):
        return True
    return isinstance(value, str) and (value == "" or _CONSTANT_RE.fullmatch(value) is not None)


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            # `name` is a person's name whether it is an object or a plain string
            if key in _DROP_KEYS or key in _PII_KEYS or (key == "name" and not _is_blank(item)):
                out[key] = REDACTED
            elif key == "payment_source" and isinstance(item, dict):
                out[key] = {
                    method: {k: v for k, v in src.items() if k in _SOURCE_SAFE}
                    if isinstance(src, dict)
                    else REDACTED
                    for method, src in item.items()
                }
            else:
                out[key] = _clean(item)
        return out
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, str):
        return _EMAIL_RE.sub(REDACTED, value)
    return value


def redact(data: Any) -> Any:
    """Return a deep copy of `data` without payer / shipping / contact data. Input is untouched."""
    return _clean(data)
