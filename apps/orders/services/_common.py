"""Helpers shared by the order services: actors, the order lock, events, alerts, stock release.

Lock order (V25): 0 advisory limit locks, 0.5 the settings row (`share_settings`, placement of
B / C only; plan-022: never lock an Order and then the settings row), 1 the Order row
(`lock_order`), 2 VariantStock rows (ONE `lock_stock` call per transaction: only `stock_for`),
3.. lots and providers, 7 profile.

Return writers (plan-012) take, after the Order (1): the CustomerReturn row, its lines, its refund
parts, the order's payment rows, its refund attempts, then `stock_for`, the lots and the
OrderLineLot rows. The customer profile is never locked. The PayPal gate takes the return rows
after the payment rows; that is safe because every writer of them holds the Order lock first.

Two notes on the order inside one service:
- Handlers that lock the customer profile (Verified grant / revoke, lock step 7) run LAST: a
  service fires `on_ledger_changed` before `on_reversal` / `on_delivered`.
- `void_open_attempts` may lock the payment-attempt rows of THIS order before the stock rows (it
  runs before `release_stock` in reject / expire / refuse). A plan-006 handler must lock only the
  attempts of the order it is given, never attempts of other orders, so no cycle can form.
"""

import logging
from collections.abc import Iterable
from typing import Any

from django.utils.translation import gettext_noop

from apps.accounts.actors import SYSTEM, Actor, is_owner, is_portal_user
from apps.accounts.models import Role, User
from apps.audit.services import log_activity
from apps.notify.models import Channel
from apps.notify.services import notify
from apps.stock.models import VariantStock
from apps.stock.services import reservations
from apps.stock.services.locks import lock_stock

from .. import hooks, pricing_providers
from ..errors import Msg, PermissionDeniedError, ValidationFailed
from ..models import Order, OrderEvent, OrderLine

logger = logging.getLogger(__name__)

__all__ = [
    "SYSTEM",
    "Actor",
    "actor_role",
    "add_event",
    "alert_owners",
    "alert_portal_users",
    "forbid_own_order",
    "fresh_actor",
    "line_ids",
    "lock_order",
    "log",
    "release_stock",
    "stock_for",
    "variant_ids",
]


def actor_role(actor: object) -> str:
    """system / owner / staff; anyone else (customer, inactive, None) is refused."""
    if actor is SYSTEM:
        return "system"
    if is_owner(actor):
        return "owner"
    if is_portal_user(actor):
        return "staff"
    raise PermissionDeniedError(Msg(gettext_noop("A staff or owner actor is required.")))


def fresh_actor(
    actor: Actor | None, *, owner_only: bool = False, what: str = "This action"
) -> Actor:
    """Re-read the actor's role and `is_active` from the DB. Call it AFTER the order lock, so a
    user deactivated or demoted while the request waited is refused."""
    actor_role(actor)
    if isinstance(actor, User):
        actor = User.objects.get(pk=actor.pk)
    if owner_only and not is_owner(actor):
        raise PermissionDeniedError(Msg(gettext_noop("%(what)s is for the owner only."), what=what))
    actor_role(actor)
    return actor  # type: ignore[return-value]


def forbid_own_order(order: Order, actor: Actor) -> None:
    """Staff and owner may not act on their own order: the account that placed it, or an order
    made with their own email address (a guest order under a staff address counts)."""
    if not isinstance(actor, User):
        return
    mine = order.user_id is not None and order.user_id == actor.pk
    order_email = (order.email or "").strip().lower()
    same_email = bool(order_email) and order_email == (actor.email or "").strip().lower()
    if mine or same_email:
        raise PermissionDeniedError(
            Msg(gettext_noop("You cannot do this on your own order; ask a colleague."))
        )


def lock_order(order: Order | int) -> Order:
    """The Order row FOR UPDATE (lock-order step 1). Always the first lock of a service."""
    order_id = order if isinstance(order, int) else order.pk
    try:
        return Order.objects.select_for_update().get(pk=order_id)
    except Order.DoesNotExist:
        raise ValidationFailed("No such order.", errors={"order": ["No such order."]}) from None


def line_ids(order: Order) -> list[int]:
    return list(OrderLine.objects.filter(order_id=order.pk).values_list("id", flat=True))


def variant_ids(order: Order) -> list[int]:
    return sorted(
        set(OrderLine.objects.filter(order_id=order.pk).values_list("variant_id", flat=True))
    )


def stock_for(order: Order) -> dict[int, VariantStock]:
    """The ONE `lock_stock` call of the transaction, for every variant on the order."""
    return lock_stock(variant_ids(order))


def release_stock(order: Order) -> int:
    """Give the order's held units back (idempotent) and release provider resources."""
    ids = line_ids(order)
    stocks = stock_for(order)
    units = reservations.release(ids, stocks)
    for provider in pricing_providers.get_providers():
        provider.release(order)
    return units


def add_event(
    order: Order,
    type: str,
    *,
    actor: Actor | None = None,
    from_status: str = "",
    to_status: str = "",
    reason: str = "",
    data: dict[str, Any] | None = None,
) -> OrderEvent:
    """One timeline row. `data` never holds cost, PII or secrets."""
    event = OrderEvent.objects.create(
        order=order,
        type=type,
        from_status=from_status,
        to_status=to_status,
        user=actor if isinstance(actor, User) else None,
        reason=reason[:300],
        data=data or {},
    )
    hooks.fire_on_event(order, event)
    return event


def log(actor: Actor | None, action: str, order: Order, data: dict[str, Any] | None = None) -> None:
    """One ActivityLog row: order id and field names, never PII or cost."""
    log_activity(
        action,
        actor=actor if isinstance(actor, User) else None,
        object_type="orders.order",
        object_id=order.pk,
        data=data,
    )


def _alert(users: Iterable[User], key: str, title: str, message: str, url: str = "") -> None:
    for user in users:
        notify(
            template="generic",
            channel=Channel.TELEGRAM,
            user=user,
            context={"title": title, "message": message, "url": url},
            dedupe_key=f"{key}-{user.pk}",
        )


def alert_owners(key: str, title: str, message: str, url: str = "") -> None:
    """Telegram (email fallback) to every active owner; once per `key`. No PII in the text.
    `url` is the portal page of the order (a link, never customer data)."""
    _alert(User.objects.filter(role=Role.OWNER, is_active=True), key, title, message, url)


def alert_portal_users(key: str, title: str, message: str, url: str = "") -> None:
    _alert(
        User.objects.filter(role__in=[Role.OWNER, Role.STAFF], is_active=True),
        key,
        title,
        message,
        url,
    )
