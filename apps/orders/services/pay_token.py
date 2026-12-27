"""The QR pay token (plan-006 F9, S12, A11). plan-005 reserved the three columns on `Order`.

A staff member shows a QR that carries a 15-minute, single-use, PAY-ONLY token (for a held counter
sale, plan-024, the token lives until the hold ends). Only its SHA-256
hash is stored. Opening the link gives the browser a session PAY grant (key `pay_grants`), which
lets it pay the balance of that one order and nothing else: it is never a view grant, so it
shows no address, pickup PIN or customer data (A11).
"""

import hmac
from collections.abc import MutableMapping
from datetime import UTC, datetime, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from .. import hooks, tokens
from ..errors import Msg, PaymentRefused
from ..models import Channel, Order, OrderStatus
from ..selectors import balance
from ._common import Actor, add_event, forbid_own_order, fresh_actor, lock_order, log

PAY_GRANT_KEY = "pay_grants"
PAY_TOKEN_MINUTES = 15
_ISSUABLE = (OrderStatus.SHIPPED, OrderStatus.READY_FOR_PICKUP)


def issue_pay_token(order: Order | int, *, actor: Actor) -> str:
    """Staff or owner, order Shipped or Ready (or a counter sale held in New: not expired, no
    review flag, nothing in flight), balance > 0. Replaces any earlier token (its
    grants stop working), clears `used_at`, returns the raw token ONCE."""
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        now = timezone.now()
        expires = now + timedelta(minutes=PAY_TOKEN_MINUTES)
        if locked.channel == Channel.STORE and locked.status == OrderStatus.NEW:
            if (
                locked.needs_review
                or locked.expires_at is None
                or locked.expires_at <= now
                or hooks.fire_has_payment_in_flight(locked)
            ):
                raise PaymentRefused(Msg(gettext_noop("This sale cannot be paid now.")))
            expires = locked.expires_at
        elif locked.status not in _ISSUABLE:
            raise PaymentRefused(
                Msg(gettext_noop("A pay link is only for a shipped or ready order."))
            )
        if balance(locked).balance <= 0:
            raise PaymentRefused(Msg(gettext_noop("Nothing is due on this order.")))
        raw = tokens.new_raw_token()
        locked.pay_token_hash = tokens.hash_token(raw)
        locked.pay_token_expires_at = expires
        locked.pay_token_used_at = None
        locked.save(update_fields=["pay_token_hash", "pay_token_expires_at", "pay_token_used_at"])
        add_event(locked, "pay_token_issued", actor=who)
        log(who, "order.pay_token_issued", locked, {})
        return raw


def pay_token_live(order: Order) -> bool:
    """A stored token that is not expired and not used (no raw value involved)."""
    return bool(
        order.pay_token_hash
        and order.pay_token_expires_at is not None
        and order.pay_token_expires_at > timezone.now()
        and order.pay_token_used_at is None
    )


def verify_pay_token(order: Order, raw: object) -> bool:
    """Constant-time compare; False when blank, wrong, expired or already used."""
    if not isinstance(raw, str) or not raw or not pay_token_live(order):
        return False
    return hmac.compare_digest(tokens.hash_token(raw), order.pay_token_hash)


def mark_pay_token_used(order: Order | int) -> None:
    """Single use: called after a capture made under a pay grant. Idempotent. Takes the order
    lock itself (nested safe: the caller may already hold it)."""
    with transaction.atomic():
        locked = lock_order(order)
        if locked.pay_token_hash and locked.pay_token_used_at is None:
            locked.pay_token_used_at = timezone.now()
            locked.save(update_fields=["pay_token_used_at"])
            add_event(locked, "pay_token_used")


# --- session pay grants ({order_id: [hash prefix, expires]}) --------------------------------------
def set_pay_grant(
    session: MutableMapping[str, Any], order_id: int, token_hash: str, expires_at: datetime
) -> None:
    grants = dict(session.get(PAY_GRANT_KEY, {}))
    grants[str(order_id)] = [token_hash[: tokens.PREFIX_LEN], int(expires_at.timestamp())]
    session[PAY_GRANT_KEY] = grants


def has_pay_grant(session: MutableMapping[str, Any], order: Order) -> bool:
    """This order's pay grant is fresh, matches the CURRENT token hash, never outlives the
    token, and the token is unused. A rotation (new QR) or a capture ends the grant."""
    if not pay_token_live(order):
        return False
    entry = (session.get(PAY_GRANT_KEY) or {}).get(str(order.pk))
    if not isinstance(entry, list | tuple) or len(entry) != 2:
        return False
    prefix, expires = entry
    if not isinstance(prefix, str) or not isinstance(expires, int):
        return False
    if expires <= int(timezone.now().timestamp()):
        return False
    token_expiry = order.pay_token_expires_at
    if token_expiry is None or expires > int(token_expiry.timestamp()):
        return False
    return hmac.compare_digest(prefix, order.pay_token_hash[: tokens.PREFIX_LEN])


def pay_grant_expiry(session: MutableMapping[str, Any], order: Order) -> datetime | None:
    """When this session's pay grant for the order ends, or None when it has no valid grant."""
    if not has_pay_grant(session, order):
        return None
    entry = session[PAY_GRANT_KEY][str(order.pk)]
    return datetime.fromtimestamp(entry[1], tz=UTC)
