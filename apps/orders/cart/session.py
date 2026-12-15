"""Anonymous cart identity: a random `cart_id` kept in the session data. It survives
`cycle_key()` (a login), so the hash used by the rate limits and `placed_session_hash` stays."""

import hashlib
import secrets
from collections.abc import MutableMapping
from typing import Any

SESSION_KEY = "cart_id"


def cart_id(session: MutableMapping[str, Any], create: bool = False) -> str | None:
    value = session.get(SESSION_KEY)
    if isinstance(value, str) and value:
        return value
    if not create:
        return None
    value = secrets.token_urlsafe(32)
    session[SESSION_KEY] = value
    return value


def session_hash(session: MutableMapping[str, Any], create: bool = False) -> str | None:
    """sha256 hex of the `cart_id` (64 chars) = `Cart.session_hash` = `placed_session_hash`."""
    cid = cart_id(session, create=create)
    return hashlib.sha256(cid.encode()).hexdigest() if cid else None
