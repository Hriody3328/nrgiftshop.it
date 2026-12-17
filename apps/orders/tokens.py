"""Guest access to an order (O11, V22): a random token in the email link, only its SHA-256 hash
is stored. A session grant is per order and carries the first 16 hex characters of the hash,
so a rotation (resend-link) ends every older grant. No HTTP here: Build B adds the views.
"""

import hashlib
import hmac
import secrets
from collections.abc import MutableMapping
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone

GRANT_KEY = "order_grants"
PREFIX_LEN = 16
FINAL_STATUSES = frozenset(
    {"delivered", "cancelled", "expired", "rejected", "delivery_refused", "returned"}
)
# Done: nothing is left to pay or deliver (a partial return was refunded, so no open balance).
DONE_STATUSES = FINAL_STATUSES | {"partially_returned"}

# The statuses of a PayPal `late` refund AND of the manual `late` code: one tuple, so they cannot
# drift. A refund after a delivery waits for the plan-012 return flow.
LATE_REFUND_STATUSES = ("expired", "rejected", "cancelled")


def new_raw_token() -> str:
    """32 random bytes, url-safe."""
    return secrets.token_urlsafe(32)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def final_expiry(now: datetime | None = None) -> datetime:
    return (now or timezone.now()) + timedelta(days=settings.ORDER_TOKEN_DAYS_AFTER_FINAL)


def verify_token(access_token_hash: str, token_expires_at: datetime | None, raw: object) -> bool:
    """True for the current, unexpired token. Everything else (blank, wrong, expired) is False."""
    if not isinstance(raw, str) or not raw or not access_token_hash:
        return False
    if token_expires_at is not None and token_expires_at <= timezone.now():
        return False
    return hmac.compare_digest(hash_token(raw), access_token_hash)


def email_matches(order_email: str | None, given: object) -> bool:
    """Normalised, constant-time (resend-link only rotates when this is True)."""
    if not order_email or not isinstance(given, str):
        return False
    a, b = order_email.strip().lower().encode(), given.strip().lower().encode()
    return hmac.compare_digest(a, b)


# --- session grants ({order_id: (hash prefix, expires)} kept as JSON-safe lists) --------------
def set_grant(session: MutableMapping[str, Any], order_id: int, access_token_hash: str) -> None:
    grants = dict(session.get(GRANT_KEY, {}))
    expires = timezone.now() + timedelta(hours=settings.ORDER_GRANT_HOURS)
    grants[str(order_id)] = [access_token_hash[:PREFIX_LEN], int(expires.timestamp())]
    session[GRANT_KEY] = grants


def has_grant(
    session: MutableMapping[str, Any],
    order_id: int,
    access_token_hash: str,
    token_expires_at: datetime | None = None,
) -> bool:
    """The grant of this one order, still fresh, matching the CURRENT token hash."""
    if not access_token_hash:
        return False
    if token_expires_at is not None and token_expires_at <= timezone.now():
        return False
    entry = (session.get(GRANT_KEY) or {}).get(str(order_id))
    if not isinstance(entry, list | tuple) or len(entry) != 2:
        return False
    prefix, expires = entry
    if not isinstance(prefix, str) or not isinstance(expires, int):
        return False
    if expires <= int(timezone.now().timestamp()):
        return False
    return hmac.compare_digest(prefix, access_token_hash[:PREFIX_LEN])
