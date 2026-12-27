"""The transition table as DATA, and the one function every service uses to change a status
(F6, V10, V12, V15, V17, V27). Anything not in `TABLE` is refused.

Actors are roles: `system` (a job or a ledger hook), `staff`, `owner`, `customer` (customers only
start orders and ask for a cancel; neither is a status change here). Store (counter-sale) orders
are created already Delivered by `create_counter_sale`, except a PayPal QR sale (plan-024), which
waits in New with its stock held and then is Delivered, Expired or Cancelled. Besides those, store
orders have only the return rules (plan-012). Every rule names its channels, online only unless it
says otherwise.

Partially returned / Returned are set by the system when a return is finished: the units that
came back in every finished (refunded or closed) return against the units of the order.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import F, Max, Sum
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.shop import selectors as shop_selectors

from . import hooks
from .emails import portal_order_url
from .errors import Msg, Overpaid, TransitionRefused
from .models import (
    CustomerReturnLine,
    Order,
    OrderCredit,
    OrderEvent,
    OrderLine,
    OrderStatus,
    Payment,
    ReturnStatus,
)
from .selectors import balance
from .services._common import (
    SYSTEM,
    Actor,
    actor_role,
    add_event,
    alert_portal_users,
    release_stock,
)
from .tokens import DONE_STATUSES, final_expiry

S = OrderStatus
ONLINE = "online"


@dataclass(frozen=True)
class Rule:
    from_status: str
    to_status: str
    actors: frozenset[str]
    guards: tuple[str, ...] = ()
    channels: frozenset[str] = frozenset({ONLINE})


def _rule(
    src: str,
    dst: str,
    actors: tuple[str, ...],
    *guards: str,
    channels: tuple[str, ...] = (ONLINE,),
) -> Rule:
    return Rule(src, dst, frozenset(actors), guards, frozenset(channels))


_STAFF = ("staff", "owner")
_ANY = (ONLINE, "store")  # returns, and how a held counter sale ends
TABLE: tuple[Rule, ...] = (
    # V10: A is confirmed by the system (full verified PayPal money); B and C by staff.
    _rule(S.NEW, S.CONFIRMED, ("system", *_STAFF), "no_review", "confirm_money"),
    _rule(S.NEW, S.REJECTED, _STAFF, "option_c"),
    _rule(S.NEW, S.EXPIRED, ("system",), channels=_ANY),
    # plan-024: a held PayPal counter sale. System: verified PayPal money. Staff / owner: only
    # through a switch to cash / card / bank or a cleared review.
    _rule(S.NEW, S.DELIVERED, ("system", *_STAFF), "no_review", "store_money", channels=("store",)),
    # D2 / V17: staff only while nothing is paid; owner always. Never while a payment is in flight.
    _rule(S.NEW, S.CANCELLING, _STAFF, "no_in_flight", "staff_only_unpaid", channels=_ANY),
    _rule(S.CONFIRMED, S.CANCELLING, _STAFF, "no_in_flight", "staff_only_unpaid"),
    _rule(S.CONFIRMED, S.SHIPPED, _STAFF, "no_review"),
    _rule(S.CONFIRMED, S.READY_FOR_PICKUP, _STAFF, "no_review"),
    _rule(S.SHIPPED, S.DELIVERED, _STAFF, "no_review", "balance_zero"),
    _rule(S.READY_FOR_PICKUP, S.DELIVERED, _STAFF, "no_review", "balance_zero"),
    _rule(S.SHIPPED, S.DELIVERY_REFUSED, _STAFF),
    _rule(S.READY_FOR_PICKUP, S.DELIVERY_REFUSED, _STAFF),
    # V15: finished by the system once nothing is paid. V12: the owner may abort.
    _rule(S.CANCELLING, S.CANCELLED, ("system",), "paid_zero_no_pending", channels=_ANY),
    _rule(S.CANCELLING, S.NEW, ("owner",), "abort_allowed"),
    _rule(S.CANCELLING, S.CONFIRMED, ("owner",), "abort_allowed"),
    # plan-012: set by the system when a return is finished
    _rule(S.DELIVERED, S.PARTIALLY_RETURNED, ("system",), "returns_some", channels=_ANY),
    _rule(S.DELIVERED, S.RETURNED, ("system",), "returns_all", channels=_ANY),
    _rule(S.PARTIALLY_RETURNED, S.RETURNED, ("system",), "returns_all", channels=_ANY),
)

_INDEX: dict[tuple[str, str], Rule] = {(r.from_status, r.to_status): r for r in TABLE}

TIMESTAMP = {
    S.CONFIRMED: "confirmed_at",
    S.SHIPPED: "shipped_at",
    S.READY_FOR_PICKUP: "ready_at",
    S.DELIVERED: "delivered_at",
    S.REJECTED: "rejected_at",
    S.EXPIRED: "expired_at",
    S.CANCELLING: "cancelling_at",
    S.CANCELLED: "cancelled_at",
    S.DELIVERY_REFUSED: "refused_at",
}


def assert_transition(from_status: str, to_status: str, role: str, channel: str = ONLINE) -> Rule:
    """The rule for this (from, to, role, channel), or TransitionRefused."""
    rule = _INDEX.get((from_status, to_status))
    if rule is None or channel not in rule.channels or role not in rule.actors:
        raise TransitionRefused(
            Msg(gettext_noop("This status change is not allowed.")),
            from_status=from_status,
            to_status=to_status,
        )
    return rule


# --- guards (each reads the locked order; raise TransitionRefused to refuse) -------------------
Guard = Callable[[Order, str], None]


def _refuse(text: str, **params: Any) -> TransitionRefused:
    return TransitionRefused(Msg(text, **params))


def _no_review(order: Order, role: str) -> None:
    if order.needs_review:
        raise _refuse(gettext_noop("This order needs a review first."))


def _confirm_money(order: Order, role: str) -> None:
    b = balance(order)
    if role == "system":  # try_auto_confirm: A only, a full verified PayPal payment
        if order.payment_option != "A" or not (b.paypal_net > 0 and b.paypal_net >= order.total):
            raise _refuse(gettext_noop("The verified PayPal payment does not cover the order."))
        return
    if order.payment_option == "A":
        raise _refuse(gettext_noop("A paid-in-full order is confirmed by the PayPal payment only."))
    if order.payment_option == "B":
        if not (order.deposit_amount > 0 and b.paypal_net >= order.deposit_amount):
            raise _refuse(gettext_noop("The verified PayPal deposit has not been received."))
        return
    if order.payment_option == "C":  # no money needed, but not once the window is over
        if order.expires_at is None or order.expires_at <= timezone.now():
            raise _refuse(gettext_noop("This order has expired."))
        return
    raise _refuse(gettext_noop("This status change is not allowed."))


def _store_money(order: Order, role: str) -> None:
    b = balance(order)
    if role == "system":
        if not (b.paypal_net > 0 and b.paypal_net >= order.total):
            raise _refuse(gettext_noop("The verified PayPal payment does not cover the order."))
    elif b.balance != 0 or b.paid <= 0:
        raise _refuse(gettext_noop("The order still has a balance to pay."))


def _option_c(order: Order, role: str) -> None:
    if order.payment_option != "C":
        raise _refuse(gettext_noop("Only a pay-later order can be rejected."))


def _no_in_flight(order: Order, role: str) -> None:
    if hooks.fire_has_payment_in_flight(order):
        raise _refuse(gettext_noop("A payment is being processed. Try again in a few minutes."))


def _staff_only_unpaid(order: Order, role: str) -> None:
    if role == "staff" and balance(order).paid != 0:
        raise _refuse(gettext_noop("Only the owner can cancel an order that has money on it."))


def _balance_zero(order: Order, role: str) -> None:
    if balance(order).balance != 0:
        raise _refuse(gettext_noop("The order still has a balance to pay."))


def _paid_zero_no_pending(order: Order, role: str) -> None:
    if balance(order).paid != 0 or hooks.fire_has_payment_in_flight(order):
        raise _refuse(gettext_noop("The money on this order is not refunded yet."))


def _abort_allowed(order: Order, role: str) -> None:
    """V12: nothing written to the ledger since the cancel started, and back to where it was."""
    last = OrderEvent.objects.filter(order_id=order.pk, type=S.CANCELLING).order_by("-id").first()
    marks = (last.data if last else {}) or {}
    since_payment = Payment.objects.filter(
        order_id=order.pk, id__gt=marks.get("last_payment_id", 0)
    )
    since_credit = OrderCredit.objects.filter(
        order_id=order.pk, id__gt=marks.get("last_credit_id", 0)
    )
    if last is None or since_payment.exists() or since_credit.exists():
        raise _refuse(gettext_noop("Refunds were already made: finish the cancel."))
    if hooks.fire_has_payment_in_flight(order):  # A10: a cancel refund is still pending
        raise _refuse(gettext_noop("A refund is still pending: finish the cancel."))


def returned_units(order: Order) -> tuple[int, int]:
    """(units back in finished returns, units of the order). Two queries."""
    back = CustomerReturnLine.objects.filter(
        order_line__order_id=order.pk,
        customer_return__status__in=(ReturnStatus.REFUNDED, ReturnStatus.CLOSED),
    ).aggregate(n=Sum(F("qty_restock") + F("qty_damaged")))["n"]
    sold = OrderLine.objects.filter(order_id=order.pk).aggregate(n=Sum("qty"))["n"]
    return back or 0, sold or 0


def _returns_some(order: Order, role: str) -> None:
    back, sold = returned_units(order)
    if not 0 < back < sold:
        raise _refuse(gettext_noop("This status change is not allowed."))


def _returns_all(order: Order, role: str) -> None:
    back, sold = returned_units(order)
    if not 0 < sold <= back:
        raise _refuse(gettext_noop("This status change is not allowed."))


GUARDS: dict[str, Guard] = {
    "no_review": _no_review,
    "confirm_money": _confirm_money,
    "store_money": _store_money,
    "option_c": _option_c,
    "no_in_flight": _no_in_flight,
    "staff_only_unpaid": _staff_only_unpaid,
    "balance_zero": _balance_zero,
    "paid_zero_no_pending": _paid_zero_no_pending,
    "abort_allowed": _abort_allowed,
    "returns_some": _returns_some,
    "returns_all": _returns_all,
}


def apply_transition(
    order: Order,
    to_status: str,
    actor: Actor,
    *,
    reason: str = "",
    event_type: str | None = None,
    data: dict[str, Any] | None = None,
    expires_at: datetime | None = None,
) -> Order:
    """Change the status of a LOCKED order through the table: rule, guards, columns, event.
    Every service uses it; nothing else assigns `Order.status`."""
    role = actor_role(actor)
    rule = assert_transition(order.status, to_status, role, order.channel)
    for name in rule.guards:
        GUARDS[name](order, role)
    aborting = order.status == S.CANCELLING and to_status in (S.NEW, S.CONFIRMED)
    if aborting and order.previous_status != to_status:
        raise _refuse(gettext_noop("A cancel can only go back to where it started."))
    from_status = order.status
    fields = ["status"]
    order.status = to_status
    if to_status == S.CANCELLING:
        order.previous_status = from_status
        fields.append("previous_status")
        data = {
            **(data or {}),
            "last_payment_id": Payment.objects.filter(order_id=order.pk).aggregate(m=Max("id"))["m"]
            or 0,
            "last_credit_id": OrderCredit.objects.filter(order_id=order.pk).aggregate(m=Max("id"))[
                "m"
            ]
            or 0,
        }
    stamp = TIMESTAMP.get(S(to_status))
    if stamp is not None and (getattr(order, stamp) is None or to_status == S.CANCELLING):
        # A date that is already set stays (an abort back to Confirmed keeps `confirmed_at`);
        # only a new cancel gets a fresh `cancelling_at`.
        setattr(order, stamp, timezone.now())
        fields.append(stamp)
    if from_status == S.NEW or to_status == S.NEW:
        order.expires_at = expires_at if to_status == S.NEW else None
        fields.append("expires_at")
    if to_status in DONE_STATUSES and order.access_token_hash:
        order.token_expires_at = final_expiry()
        fields.append("token_expires_at")
    order.save(update_fields=fields)
    add_event(
        order,
        event_type or to_status,
        actor=actor,
        from_status=from_status,
        to_status=to_status,
        reason=reason,
        data=data,
    )
    return order


# --- the system steps (called under the order lock) ---------------------------------------------
def expiry_window(order: Order, *, now: datetime | None = None) -> datetime:
    """When a New order of this option ends: A/B after `ab_expiry_minutes`, C after
    `c_expiry_hours`; a B order that already holds its deposit also gets the long window."""
    s = shop_selectors.get_settings()
    start = now or timezone.now()
    long_window = order.payment_option == "C" or (
        order.payment_option == "B" and balance(order).paypal_net >= order.deposit_amount > 0
    )
    if long_window:
        return start + timedelta(hours=s.c_expiry_hours)
    return start + timedelta(minutes=s.ab_expiry_minutes)


def try_auto_confirm(order: Order) -> bool:
    """V10: the ONLY automatic confirm. Option A, New, no review flag, verified PayPal money
    covering the whole total (> 0). B and C are never confirmed here, and neither is a counter
    sale (plan-024: it is completed by `counter_paypal.complete_if_paid`)."""
    if order.channel == "store":
        return False
    if order.status != S.NEW or order.payment_option != "A" or order.needs_review:
        return False
    b = balance(order)
    if not (b.paypal_net > 0 and b.paypal_net >= order.total):
        return False
    apply_transition(order, S.CONFIRMED, SYSTEM, event_type="auto_confirmed")
    return True


def receive_deposit(order: Order) -> bool:
    """V13: option B, New, verified PayPal money covers the deposit -> the long window, once,
    and staff are told an order waits for confirmation."""
    if order.status != S.NEW or order.payment_option != "B" or order.deposit_amount <= 0:
        return False
    if balance(order).paypal_net < order.deposit_amount:
        return False
    if OrderEvent.objects.filter(order_id=order.pk, type="deposit_received").exists():
        return False
    live = shop_selectors.get_settings()
    order.expires_at = timezone.now() + timedelta(hours=live.c_expiry_hours)
    order.save(update_fields=["expires_at"])
    add_event(
        order, "deposit_received", actor=SYSTEM, data={"expires_at": order.expires_at.isoformat()}
    )
    if live.manual_confirm_enabled:  # off: there is no Confirm button to ask staff to press
        alert_portal_users(
            f"order-{order.pk}-deposit",
            "Order waiting for confirmation",
            f"Order {order.number}: the deposit arrived. Please confirm it.",
            url=portal_order_url(order),
        )
    return True


def close_with_credit(order: Order, status: str) -> Decimal:
    """V15: write the closing credit `amount_due - paid` so the balance ends at exactly 0.
    Returns the credit (0 when nothing was due). More money in than due, or a negative paid
    amount, raises Overpaid: the caller refuses the transition and flags the order."""
    b = balance(order)
    due = b.amount_due - b.paid
    if due < 0 or b.paid < 0:
        raise Overpaid(Msg(gettext_noop("The order has more money on it than it is worth.")))
    if due > 0:
        OrderCredit.objects.create(order=order, amount=due, reason=status, created_by=None)
    return due


def try_finish_cancel(order: Order) -> bool:
    """Cancelling -> Cancelled when nothing is paid and no refund is pending (V15): release the
    stock, close the balance. Runs after every ledger row and inside `start_cancel`."""
    if order.status != S.CANCELLING:
        return False
    if balance(order).paid != 0 or hooks.fire_has_payment_in_flight(order):
        return False
    release_stock(order)
    close_with_credit(order, "cancelled")
    apply_transition(order, S.CANCELLED, SYSTEM)
    return True


def on_ledger_changed(order: Order) -> None:
    """plan-005's handler of the `on_ledger_changed` hook: the deposit step, the automatic
    confirm (A only) and the end of a cancel. plan-006 only fires the hook."""
    order.refresh_from_db()
    receive_deposit(order)
    try_auto_confirm(order)
    try_finish_cancel(order)
