"""Webhook signature check: hex HMAC-SHA256 of the raw body, header `Sendcloud-Signature`."""

import hashlib
import hmac

SIGNATURE_HEADER = "Sendcloud-Signature"


def verify_signature(raw: bytes, header: str, secret: str) -> bool:
    if not secret or not header:
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), header.strip().lower().encode())
