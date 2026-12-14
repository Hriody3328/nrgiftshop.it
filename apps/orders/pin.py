"""Pickup PIN (V21): derived, never stored. `pin_version` changes it (owner reset, resend-link)."""

import hashlib
import hmac

from django.conf import settings


def pin_for(order_id: int, pin_version: int) -> str:
    key = str(settings.PICKUP_PIN_KEY).encode()
    digest = hmac.new(key, f"{order_id}:{pin_version}".encode(), hashlib.sha256).hexdigest()
    return f"{int(digest, 16) % 10**6:06d}"


def pin_matches(order_id: int, pin_version: int, given: object) -> bool:
    """Constant-time compare; anything that is not six digits never matches."""
    if not isinstance(given, str):
        return False
    text = given.strip()
    # ASCII digits only: `compare_digest` raises TypeError on non-ASCII text (e.g. full-width).
    if len(text) != 6 or not (text.isascii() and text.isdigit()):
        return False
    return hmac.compare_digest(pin_for(order_id, pin_version), text)
