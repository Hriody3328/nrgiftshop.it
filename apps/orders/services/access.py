"""Guest access tokens (O11, V21, V22). Only the SHA-256 hash is stored; the raw token is returned
once, to be put in an email link. Verifying and grants live in `tokens`.

`resend_link` is THE public entry (it checks the email and the rate); `rotate_token` and
`issue_token` are internal building blocks for services and jobs, never for a view.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .. import tokens
from ..models import Channel, Order, OrderEvent, OrderStatus
from ._common import SYSTEM, Actor, add_event, lock_order

_PIN_OPEN = (OrderStatus.NEW, OrderStatus.CONFIRMED, OrderStatus.READY_FOR_PICKUP)
EVENT = "link_rotated"
RESEND_WINDOW = timedelta(minutes=10)  # at most 1 rotation per order in this time
RESEND_DAY_LIMIT = 5  # and at most 5 per day


def _rotate_locked(locked: Order, actor: Actor) -> str:
    if locked.channel != Channel.ONLINE:  # a counter sale may carry an email but has no guest link
        raise ValueError("only an online order has an access link")
    raw = tokens.new_raw_token()
    locked.access_token_hash = tokens.hash_token(raw)
    fields = ["access_token_hash"]
    if locked.status in tokens.FINAL_STATUSES:
        locked.token_expires_at = tokens.final_expiry()
        fields.append("token_expires_at")
    if locked.delivery_method == "pickup" and locked.status in _PIN_OPEN:
        locked.pin_version += 1
        fields.append("pin_version")
    locked.save(update_fields=fields)
    add_event(locked, EVENT, actor=actor)
    return raw


def rotate_token(order: Order | int, *, actor: Actor = SYSTEM) -> str:
    """INTERNAL. A new token (the old one and every session grant made from it stop working).
    An order in a final status gets the 30-day expiry again; a pickup order not yet delivered
    also gets a new PIN (`pin_version + 1`), because the old link may have shown the old one."""
    with transaction.atomic():
        return _rotate_locked(lock_order(order), actor)


def issue_token(order: Order | int) -> str:
    """INTERNAL. A token for an order that has none (placed by a logged-in customer). The check
    and the rotation share one transaction and one lock, so two callers cannot both issue."""
    with transaction.atomic():
        locked = lock_order(order)
        if locked.access_token_hash:
            raise ValueError("this order already has a token; rotate it instead")
        return _rotate_locked(locked, SYSTEM)


def resend_link(order_number: str, email: str) -> str | None:
    """The "resend link" action: a new raw token, or None. None covers EVERY refusal (no such
    order, wrong email, rotated too recently, daily limit) so the caller gives one generic
    reply. The email is compared normalised and in constant time; the rate is counted from the
    `link_rotated` events under the order lock."""
    found = Order.objects.filter(
        number=(order_number or "").strip(), channel=Channel.ONLINE
    ).values_list("pk", flat=True)
    order_id = found.first()
    if order_id is None:
        tokens.email_matches("dummy@example.test", email)  # keep the work similar
        return None
    with transaction.atomic():
        locked = lock_order(order_id)
        if not tokens.email_matches(locked.email, email):
            return None
        now = timezone.now()
        events = OrderEvent.objects.filter(order_id=locked.pk, type=EVENT)
        if events.filter(at__gt=now - RESEND_WINDOW).exists():
            return None
        if events.filter(at__gt=now - timedelta(days=1)).count() >= RESEND_DAY_LIMIT:
            return None
        return _rotate_locked(locked, SYSTEM)
