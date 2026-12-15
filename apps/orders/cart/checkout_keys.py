"""Stateless, bound checkout keys. `issue(binding)` = 22-char nonce + "." + 40 hex of an HMAC over
the binding (63 chars, fits `Order.checkout_key`). One-time use is enforced by the UNIQUE column
and the replay path of `place_order`; a key issued to another binding is simply invalid."""

import hashlib
import hmac
import secrets
from typing import Any

from django.conf import settings

from . import session as cart_session

NONCE_LEN = 22
MAC_LEN = 40


def binding_for(user_pk: int | None, session_hash: str | None) -> str:
    return f"u:{user_pk}" if user_pk is not None else f"c:{session_hash or ''}"


def binding(request: Any) -> str:
    """`u:<user pk>` for an account, else `c:<session hash>` (the session gets a cart_id)."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        return binding_for(user.pk, None)
    return binding_for(None, cart_session.session_hash(request.session, create=True))


def _mac(binding: str, nonce: str) -> str:
    msg = f"orders.ck:{binding}:{nonce}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()[:MAC_LEN]


def issue(binding: str) -> str:
    nonce = secrets.token_urlsafe(16)[:NONCE_LEN]
    return f"{nonce}.{_mac(binding, nonce)}"


def is_valid(key: object, binding: str) -> bool:
    if not isinstance(key, str):
        return False
    nonce, dot, mac = key.partition(".")
    if not dot or len(nonce) != NONCE_LEN or len(mac) != MAC_LEN:
        return False
    return hmac.compare_digest(mac.encode(), _mac(binding, nonce).encode())
