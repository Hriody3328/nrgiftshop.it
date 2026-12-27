"""PayPal QR at the counter (plan-024): a store order held unpaid in New (option A, stock
reserved, `expires_at` set) until the capture gate has recorded a verified payment.

`complete_if_paid` is an `on_ledger_changed` handler: it runs inside the capture transaction, so
the delivery is done in a savepoint and can never undo the record of real money. Staff may switch
the same sale to cash / card / bank, cancel it or show a new QR. Expiry and cancel are the normal
order ones. Lock order as everywhere: the Order row first, then payments / attempts, then stock.

"PayPal is configured" is checked by the caller (`orders` never imports `payments`).
"""

import logging
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal

from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import User
from apps.stock.errors import StockError
from apps.stock.services import reservations

from .. import hooks, pricing_providers
from ..errors import Msg, PaymentInFlight, TransitionRefused
from ..models import Channel, Order, OrderStatus
from ..pricing import QuoteItem
from ..selectors import balance
from ._common import (
    SYSTEM,
    Actor,
    add_event,
    forbid_own_order,
    fresh_actor,
    lock_order,
    log,
    stock_for,
)
from .counter import (
    CounterContact,
    CounterSale,
    SaleWaiting,
    check_seller,
    clean_contact,
    clean_sale_key,
    create_store_order,
    priced_sale,
    replay_or_guard,
    waiting_sale_of,
)
from .ledger import insert_staff_payment, parse_method, parse_reference
from .lifecycle import deliver_locked, start_cancel
from .pay_token import issue_pay_token
from .review import flag_review

__all__ = [
    "COUNTER_QR_HOLD_MINUTES",
    "COUNTER_QR_MAX_MINUTES",
    "HoldRefused",
    "SaleWaiting",
    "cancel_held",
    "complete_after_review",
    "complete_if_paid",
    "hold_counter_sale",
    "renew_hold",
    "switch_payment",
    "waiting_sale_of",
]

logger = logging.getLogger(__name__)

COUNTER_QR_HOLD_MINUTES = 15  # a hold, restarted by "New QR"
COUNTER_QR_MAX_MINUTES = 60  # never beyond this after the sale was made
MIN_QR_MINUTES = 5  # no new QR when the limit leaves less than this
PAID_LATE_GRACE = timedelta(minutes=10)  # later than this after the hold: the owner decides
PAID_LATE = "store_paid_late"
COMPLETION_FAILED = "store_completion_failed"
CANCEL_REASON = "Counter PayPal sale cancelled"
# The deferred triggers of the stock tables (stock migrations 0002, 0005, 0012, 0013).
_STOCK_CHECKS = (
    "stock_variantstock_invariant, stock_stocklot_invariant, stock_damagedlot_invariant, "
    "stock_stockreservation_invariant, stock_stockmovement_return_invariant, "
    "stock_check_line_lot_returns"
)


class HoldRefused(TransitionRefused):
    """This action is not possible on the sale any more. 409. `code`: `not_waiting`, `review`,
    `expired`, `paid`, `time_limit`, `already_shown`, `amount` or `completion_failed`."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(Msg(text))
        self.code = code


def _not_waiting() -> HoldRefused:
    return HoldRefused("not_waiting", gettext_noop("This sale is not waiting for payment."))


def _in_process() -> PaymentInFlight:
    return PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))


def _lock_held(order: Order | int) -> Order:
    locked = lock_order(order)
    if locked.channel != Channel.STORE or locked.status != OrderStatus.NEW:
        raise _not_waiting()
    return locked


def _check_open(order: Order) -> None:
    """A held sale staff may still act on: no flag, nothing in flight or paid, not expired."""
    if order.needs_review:
        raise HoldRefused("review", gettext_noop("This order needs a review first."))
    if hooks.fire_has_payment_in_flight(order):
        raise _in_process()
    if balance(order).paid != 0:
        raise HoldRefused("paid", gettext_noop("This sale already has money on it."))
    if order.expires_at is None or order.expires_at <= timezone.now():
        raise HoldRefused("expired", gettext_noop("This sale has expired."))


# --- hold ------------------------------------------------------------------------------------
def hold_counter_sale(
    lines: Sequence[QuoteItem],
    *,
    actor: User,
    customer: User | None = None,
    contact: CounterContact | None = None,
    coupon_code: str = "",
    sale_key: str = "",
    expected_total: Decimal | None = None,
    other_customer: bool = False,
) -> CounterSale:
    """`place_counter_sale` without the payment: the same checks, then an order in New with the
    stock, offers and coupon reserved. No payment row, no cost. A replay of the key returns the
    first order, whatever its method or status."""
    check_seller(actor)
    key = clean_sale_key(sale_key)
    items = tuple(lines)
    typed = clean_contact(customer, contact)
    with transaction.atomic():
        done = replay_or_guard(actor, key, typed[2], other_customer=other_customer)
        if done is not None:
            return CounterSale(done, replayed=True)
        who, q = priced_sale(
            items,
            actor=actor,
            customer=customer,
            coupon_code=coupon_code,
            expected_total=expected_total,
        )
        order = create_store_order(
            q,
            actor=actor,
            who=who,
            customer=customer,
            typed=typed,
            key=key,
            status=OrderStatus.NEW,
            payment_option="A",
            expires_at=timezone.now() + timedelta(minutes=COUNTER_QR_HOLD_MINUTES),
        )
        stocks = stock_for(order)
        reservations.reserve(
            [reservations.LineQty(ln.pk, ln.variant_id, ln.qty) for ln in order.lines.all()],
            stocks,
        )
        for provider in pricing_providers.get_providers():
            provider.reserve(order, q)
        add_event(order, "counter_paypal_started", actor=who, to_status=OrderStatus.NEW)
        log(who, "order.counter_paypal_started", order, {})
        return CounterSale(order, replayed=False)


# --- completion ------------------------------------------------------------------------------
def _set_stock_checks(mode: str) -> None:
    with connection.cursor() as cur:
        cur.execute(f"SET CONSTRAINTS {_STOCK_CHECKS} {mode}")


def _complete(order: Order, who: Actor) -> None:
    deliver_locked(order, who, event_type="counter_paypal_done")


def _deliver_checked(order: Order, who: Actor) -> None:
    """Deliver in a savepoint. A stock violation must fail HERE, not at COMMIT, where it would
    take the whole transaction with it."""
    with transaction.atomic():
        _complete(order, who)
        _set_stock_checks("IMMEDIATE")
        _set_stock_checks("DEFERRED")


def _complete_or_refuse(order: Order, who: Actor) -> None:
    """For a person's action: a delivery that fails refuses the whole action, in plain words."""
    try:
        _deliver_checked(order, who)
    except (StockError, DatabaseError) as exc:
        logger.error("order %s: completion refused (%s)", order.pk, type(exc).__name__)
        raise HoldRefused(
            "completion_failed",
            gettext_noop(
                "The sale could not be completed because the stock records are wrong. Nothing "
                "was saved. Do not give the goods. Give back any money you just took and ask "
                "the owner to check the stock."
            ),
        ) from exc


def _flag(order: Order, reason: str) -> None:
    """Flag and alert the owners. Never raises: the payment row of the caller must commit."""
    try:
        flag_review(order.pk, reason)
        order.refresh_from_db()
    except Exception as exc:
        logger.error("order %s: could not flag %s (%s)", order.pk, reason, type(exc).__name__)


def complete_if_paid(order: Order) -> None:
    """The `on_ledger_changed` handler (the caller holds the Order lock): deliver a held sale
    whose verified PayPal money covers the total. It NEVER raises into the caller."""
    if order.channel != Channel.STORE or order.status != OrderStatus.NEW or order.needs_review:
        return
    paid = balance(order).paypal_net
    if not (paid > 0 and paid >= order.total):
        return
    if order.expires_at is not None and timezone.now() > order.expires_at + PAID_LATE_GRACE:
        _flag(order, PAID_LATE)  # the customer has probably left: a person decides
        return
    try:
        _deliver_checked(order, SYSTEM)
    except Exception as exc:  # anything: the money is booked, only the delivery is behind
        logger.warning("order %s: completion failed (%s)", order.pk, type(exc).__name__)
        order.refresh_from_db()
        _flag(order, COMPLETION_FAILED)


def complete_after_review(order: Order | int, *, actor: Actor, reason: str = "") -> Order:
    """Owner: settle a held sale after a review, with no time limit. Paid in full: deliver.
    Nothing paid: only the flag goes (the sale then expires as usual). Any other amount: refused,
    the owner cancels and refunds. A delivery error is refused and nothing changes."""
    with transaction.atomic():
        locked = _lock_held(order)
        who = fresh_actor(actor, owner_only=True, what="Clearing a review flag")
        forbid_own_order(locked, who)
        paid = balance(locked).paid
        if paid != 0 and paid != locked.total:
            raise HoldRefused(
                "amount",
                gettext_noop("The money does not match the total. Cancel the order and refund it."),
            )
        if paid != 0 and hooks.fire_has_payment_in_flight(locked):
            raise _in_process()
        if locked.needs_review:
            locked.needs_review = False
            locked.review_reason = ""
            locked.save(update_fields=["needs_review", "review_reason"])
            add_event(locked, "review_cleared", actor=who, reason=reason)
            log(who, "order.review_cleared", locked, {})
        if paid != 0:
            _complete_or_refuse(locked, who)
        return locked


# --- staff actions ---------------------------------------------------------------------------
def switch_payment(order: Order | int, *, method: str, reference: str = "", actor: User) -> Order:
    """The customer pays cash / card / bank instead: same order, same prices. Refused while
    PayPal is processing, once expired, paid or flagged, and on the actor's own order."""
    staff_method = parse_method(method)
    ref = parse_reference(staff_method, reference)
    with transaction.atomic():
        locked = _lock_held(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        _check_open(locked)
        hooks.fire_void_open_attempts(locked, "counter_switched")
        row = insert_staff_payment(locked, staff_method, locked.total, ref, who)
        add_event(
            locked,
            "counter_paypal_switched",
            actor=who,
            data={"payment_id": row.pk, "method": staff_method.value},
        )
        log(who, "order.counter_paypal_switched", locked, {"method": staff_method.value})
        hooks.fire_on_ledger_changed(locked)
        _complete_or_refuse(locked, who)
        return locked


def cancel_held(order: Order, *, actor: User, expected_paid: Decimal | None = None) -> Order:
    """Cancel a held sale: staff while nothing is paid and nothing is flagged, the owner always
    (then the money is refunded before the stock is free), never while PayPal is processing.
    `expected_paid` (what the screen showed): money that landed since raises `StaleOrder`."""
    if order.channel != Channel.STORE:
        raise _not_waiting()
    try:
        return start_cancel(order, actor=actor, reason=CANCEL_REASON, expected_paid=expected_paid)
    except TransitionRefused:
        if hooks.fire_has_payment_in_flight(order):
            raise _in_process() from None
        raise


def renew_hold(order: Order | int, *, actor: User, first_only: bool = False) -> str:
    """A new QR: the hold restarts (15 min, at most 60 min after the sale), unfinished PayPal
    attempts are voided and a new pay token is returned ONCE (the old QR stops working).
    `first_only` refuses when a QR was ever made (a page load must not replace it)."""
    with transaction.atomic():
        locked = _lock_held(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        _check_open(locked)
        if first_only and locked.pay_token_hash:
            raise HoldRefused("already_shown", gettext_noop("The QR was already shown."))
        now = timezone.now()
        limit = locked.created_at + timedelta(minutes=COUNTER_QR_MAX_MINUTES)
        if limit - now < timedelta(minutes=MIN_QR_MINUTES):
            raise HoldRefused(
                "time_limit",
                gettext_noop("This sale is too old for a new QR. Cancel it and start again."),
            )
        hooks.fire_void_open_attempts(locked, "new_qr")
        locked.expires_at = min(now + timedelta(minutes=COUNTER_QR_HOLD_MINUTES), limit)
        locked.save(update_fields=["expires_at"])
        return issue_pay_token(locked, actor=who)
