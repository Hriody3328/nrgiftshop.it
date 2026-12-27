"""Order status services (F6-F10, O7-O10): every change goes through `apply_transition`.

Each service: Order row lock FIRST, actor re-read, guards, then at most ONE `lock_stock` call.
Staff services refuse confirm, payment and deliver on the actor's own order (V30).
"""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.core.money import quantize_money
from apps.shop import selectors as shop_selectors
from apps.stock.services import reservations

from .. import hooks, pricing_providers, rules
from ..actions import PICKUP_LIVE
from ..emails import portal_order_url
from ..errors import (
    Msg,
    Overpaid,
    PaymentInFlight,
    PinBlocked,
    PinWrong,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from ..models import (
    CancelRequestOutcome,
    Channel,
    Order,
    OrderCost,
    OrderLine,
    OrderLineCost,
    OrderStatus,
)
from ..pin import pin_matches
from ..selectors import balance, cancel_request_is_open, settings_snapshot
from ..transitions import (
    apply_transition,
    close_with_credit,
    expiry_window,
    try_finish_cancel,
)
from ._common import (
    Actor,
    add_event,
    alert_owners,
    forbid_own_order,
    fresh_actor,
    line_ids,
    lock_order,
    log,
    release_stock,
    stock_for,
)
from .ledger import insert_staff_payment, parse_amount, parse_method, parse_reference
from .pay_token import pay_token_live
from .review import flag_review, revoke_verified_or_flag

S = OrderStatus
PIN_MAX_FAILURES = settings.PICKUP_PIN_MAX_FAILURES


class RejectBlocked(TransitionRefused):
    """A New C order cannot be rejected because money or a review flag is on it."""


@contextmanager
def _flag_on(order: Order | int, error: type[Exception], reason: str) -> Iterator[None]:
    """A refusal raises, and the rollback would also undo a flag written inside; so the flag is
    written here, after the failed transaction is gone (the owner decides what happens)."""
    order_id = order if isinstance(order, int) else order.pk
    try:
        yield
    except error:
        flag_review(order_id, reason)
        raise


def _flag_if_overpaid(order: Order | int) -> AbstractContextManager[None]:
    return _flag_on(order, Overpaid, "overpaid")


def _check_still(order: Order, *, status: str | None = None, paid: Decimal | None = None) -> None:
    """Owner-action guard under the lock: the status / paid amount the screen showed must still
    hold (`StaleOrder`, nothing written). `paid=Decimal("0")` is the "it looked unpaid" check of
    the `/act/` path that skips the confirm page."""
    if status is not None and order.status != status:
        raise StaleOrder()
    if paid is not None and balance(order).paid != paid:
        raise StaleOrder()


def _reason(value: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValidationFailed(errors={"reason": [Msg(gettext_noop("Give a reason."))]})
    return text


def _require_manual_confirm() -> None:
    """Plan-022: with Manual confirm off, only the full online payment confirms an order.
    Read AFTER `lock_order` (plain read: no path locks an Order and then the settings row)."""
    if not shop_selectors.get_settings().manual_confirm_enabled:
        raise TransitionRefused(Msg(gettext_noop("Manual confirm is turned off in Settings.")))


def _confirm(order: Order | int, actor: Actor, option: str) -> Order:
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        if locked.payment_option != option:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        _require_manual_confirm()
        apply_transition(locked, S.CONFIRMED, who)
        log(who, "order.confirmed", locked, {"option": option})
        return locked


def confirm_c(order: Order | int, *, actor: Actor) -> Order:
    """New -> Confirmed for a pay-later order: no money needed, not expired (V10)."""
    return _confirm(order, actor, "C")


def confirm_b(order: Order | int, *, actor: Actor) -> Order:
    """New -> Confirmed for a deposit order: the verified PayPal deposit must be in (V10)."""
    return _confirm(order, actor, "B")


def reject(order: Order | int, *, actor: Actor, reason: str) -> Order:
    """New C order -> Rejected: releases the stock and closes the balance. Refused while money
    is on the order or it needs a review (the owner decides those)."""
    text = _reason(reason)
    order_id = order if isinstance(order, int) else order.pk
    with (
        _flag_if_overpaid(order_id),
        _flag_on(order_id, RejectBlocked, "reject_with_money"),
        transaction.atomic(),
    ):
        locked = lock_order(order_id)
        who = fresh_actor(actor)
        blocked = locked.needs_review or balance(locked).paid != 0
        if blocked and locked.status == S.NEW and locked.payment_option == "C":
            raise RejectBlocked(
                Msg(
                    gettext_noop("This order has money or a review flag: the owner must handle it.")
                )
            )
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        hooks.fire_void_open_attempts(locked, "rejected")
        apply_transition(locked, S.REJECTED, who, reason=text)
        release_stock(locked)
        close_with_credit(locked, "rejected")
        log(who, "order.rejected", locked, {})
        return locked


def _physical(
    order: Order | int, actor: Actor, to_status: str, pickup: bool, *, ship_check: bool = False
) -> Order:
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        forbid_own_order(locked, who)
        if (locked.delivery_method == "pickup") != pickup:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        if ship_check:
            hooks.fire_ship_check(locked)  # e.g. fulfilment: Standard needs live tracking (Q6)
        apply_transition(locked, to_status, who)
        log(who, f"order.{to_status}", locked, {})
        return locked


def ship(order: Order | int, *, actor: Actor) -> Order:
    """Confirmed -> Shipped (not for pickup orders). Blocked by the review flag."""
    return _physical(order, actor, S.SHIPPED, pickup=False, ship_check=True)


def ready(order: Order | int, *, actor: Actor) -> Order:
    """Confirmed -> Ready for pickup (pickup orders only). Blocked by the review flag."""
    return _physical(order, actor, S.READY_FOR_PICKUP, pickup=True)


# --- the pickup PIN ------------------------------------------------------------------------------
def _check_pin(order: Order, given: str) -> Exception | None:
    """None when no PIN is needed or it is right. A wrong PIN is COUNTED here (and the fifth
    alerts the owner) and returned, not raised, so the count survives; the caller raises it
    after its transaction ends."""
    if order.delivery_method != "pickup":
        return None
    if order.pin_failures >= PIN_MAX_FAILURES:
        return PinBlocked(Msg(gettext_noop("Too many wrong PINs. The owner must reset the PIN.")))
    if pin_matches(order.pk, order.pin_version, given):
        return None
    order.pin_failures += 1
    order.save(update_fields=["pin_failures"])
    add_event(order, "pin_failed", data={"failures": order.pin_failures})
    if order.pin_failures >= PIN_MAX_FAILURES:
        alert_owners(
            f"order-{order.pk}-pinlock-{order.pin_version}",
            "Pickup PIN blocked",
            f"Order {order.number}: 5 wrong pickup PINs. Delivery is blocked until you reset it.",
            url=portal_order_url(order),
        )
        return PinBlocked(Msg(gettext_noop("Too many wrong PINs. The owner must reset the PIN.")))
    return PinWrong(Msg(gettext_noop("The pickup PIN is wrong.")))


def reset_pin(
    order: Order | int, *, actor: Actor, reason: str, expected_pin_version: int | None = None
) -> Order:
    """Owner only: a new PIN (`pin_version + 1`) and a fresh try counter, for a live pickup order.
    `expected_pin_version` (the version the screen showed) is compared under the lock: a mismatch
    raises `StaleOrder`, so a double tap resets once."""
    text = _reason(reason)
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor, owner_only=True, what="Resetting a PIN")
        if expected_pin_version is not None and locked.pin_version != expected_pin_version:
            raise StaleOrder()
        if locked.delivery_method != "pickup" or locked.status not in PICKUP_LIVE:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        locked.pin_version += 1
        locked.pin_failures = 0
        locked.save(update_fields=["pin_version", "pin_failures"])
        add_event(locked, "pin_reset", actor=who, reason=text)
        log(who, "order.pin_reset", locked, {})
        return locked


# --- delivery ------------------------------------------------------------------------------------
def record_costs(order: Order, taken: list[reservations.LotTaken]) -> None:
    """Owner-only cost and profit from the lots the units came from (V24)."""
    for line in OrderLine.objects.filter(order_id=order.pk):
        parts = [t for t in taken if t.order_line_id == line.pk]
        cost = quantize_money(sum((t.unit_cost * t.qty for t in parts), Decimal("0")))
        revenue = line.unit_price * line.qty - line.coupon_share
        OrderLineCost.objects.create(
            order_line=line,
            cost_total=cost,
            profit=quantize_money(revenue - cost),
            cost_mixed_vat=len({t.cost_includes_vat for t in parts}) > 1,
        )
    method = next(
        (m for m in shop_selectors.shipping_methods() if m.code == order.delivery_method), None
    )
    OrderCost.objects.create(
        order=order, shipping_cost_to_shop=method.cost_to_shop if method else Decimal("0.00")
    )


def _end_pay_token(order: Order) -> None:
    if pay_token_live(order):
        order.pay_token_expires_at = timezone.now()
        order.save(update_fields=["pay_token_expires_at"])


def deliver_locked(order: Order, who: Actor, *, event_type: str | None = None) -> None:
    """Deliver the reserved stock of a LOCKED order: open PayPal attempts and the pay token end
    (R9), then status, then stock (ONE lock_stock), then the cost rows, then the hook."""
    hooks.fire_void_open_attempts(order, "delivered")
    _end_pay_token(order)
    apply_transition(order, S.DELIVERED, who, event_type=event_type)
    stocks = stock_for(order)
    taken = reservations.consume(line_ids(order), stocks, user=who)
    for provider in pricing_providers.get_providers():
        provider.consume(order)
    record_costs(order, taken)
    log(who, "order.delivered", order, {})
    hooks.fire_on_delivered(order)


def _deliverable(order: Order, who: Actor) -> None:
    forbid_own_order(order, who)
    if order.status not in (S.SHIPPED, S.READY_FOR_PICKUP):
        raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))


def deliver(order: Order | int, *, actor: Actor, pin: str = "") -> Order:
    """Shipped / Ready -> Delivered. Balance 0 (re-read under the lock), no review flag, and the
    pickup PIN for pickup orders. Consumes the stock FIFO and freezes cost and profit."""
    failure: Exception | None = None
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        _deliverable(locked, who)
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        failure = _check_pin(locked, pin)
        if failure is None:
            deliver_locked(locked, who)
    if failure is not None:
        raise failure
    return locked


def collect_and_deliver(
    order: Order | int,
    *,
    actor: Actor,
    method: str,
    amount: Decimal,
    reference: str = "",
    pin: str = "",
) -> Order:
    """Take EXACTLY the balance in cash / card terminal / bank transfer (never PayPal) and
    deliver, in one transaction (O8)."""
    failure: Exception | None = None
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor)
        _deliverable(locked, who)
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        staff_method = parse_method(method)
        value = parse_amount(amount)
        ref = parse_reference(staff_method, reference)
        if value != balance(locked).balance:
            raise TransitionRefused(
                Msg(gettext_noop("The amount must be exactly the balance to pay."))
            )
        failure = _check_pin(locked, pin)
        if failure is None:
            row = insert_staff_payment(locked, staff_method, value, ref, who)
            add_event(locked, "payment_recorded", actor=who, data={"payment_id": row.pk})
            log(who, "order.payment_recorded", locked, {"payment_id": row.pk, "method": method})
            hooks.fire_on_ledger_changed(locked)
            deliver_locked(locked, who)
    if failure is not None:
        raise failure
    return locked


def refuse_delivery(
    order: Order | int,
    *,
    actor: Actor,
    reason: str,
    deposit: str | None = None,
    expected_status: str | None = None,
    expected_paid: Decimal | None = None,
) -> Order:
    """Shipped / Ready -> Delivery refused: release the stock, take Verified away, close the
    balance with a credit. `deposit` is `keep` (the shop keeps what was paid) or `refund` (the
    owner refunds it afterwards); only the owner may differ from `refused_deposit_default`.
    `expected_status` / `expected_paid` (what the screen showed) are compared under the lock:
    a mismatch raises `StaleOrder`. `expected_paid=Decimal("0")` is the "it looked unpaid" check."""
    text = _reason(reason)
    order_id = order if isinstance(order, int) else order.pk
    with _flag_if_overpaid(order_id), transaction.atomic():
        locked = lock_order(order_id)
        who = fresh_actor(actor)
        _check_still(locked, status=expected_status, paid=expected_paid)
        forbid_own_order(locked, who)
        default = shop_selectors.get_settings().refused_deposit_default
        choice = deposit or default
        if choice not in ("keep", "refund"):
            raise ValidationFailed(
                errors={"deposit": [Msg(gettext_noop("Choose keep or refund."))]}
            )
        if choice != default:
            fresh_actor(who, owner_only=True, what="Choosing the deposit outcome")
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        hooks.fire_void_open_attempts(locked, "delivery_refused")
        apply_transition(locked, S.DELIVERY_REFUSED, who, reason=text, data={"deposit": choice})
        release_stock(locked)
        close_with_credit(locked, "delivery_refused")
        revoke_verified_or_flag(locked, "delivery refused")
        # Always tell the owners: a refused delivery costs the shop money (V30, O17).
        paid = balance(locked).paid
        note = f" Refund the {paid} EUR deposit." if choice == "refund" and paid > 0 else ""
        alert_owners(
            f"order-{locked.pk}-delivery-refused",
            "Delivery refused",
            f"Order {locked.number}: delivery was refused ({choice}).{note}",
            url=portal_order_url(locked),
        )
        log(who, "order.delivery_refused", locked, {"deposit": choice})
        return locked


# --- cancel --------------------------------------------------------------------------------------
def _close_request(order: Order, outcome: str) -> None:
    order.cancel_request_closed_at = timezone.now()
    order.cancel_request_outcome = outcome
    order.save(update_fields=["cancel_request_closed_at", "cancel_request_outcome"])


def start_cancel(
    order: Order | int,
    *,
    actor: Actor,
    reason: str,
    from_request: bool = False,
    note: str = "",
    expected_status: str | None = None,
    expected_paid: Decimal | None = None,
) -> Order:
    """New / Confirmed -> Cancelling. Staff only while nothing is paid (D2); refused while a
    payment is in flight; open attempts are voided. With nothing paid the same transaction
    goes on to Cancelled (release and close). Any open customer request is closed as approved;
    `from_request=True` also requires one. The optional staff `note` goes to the ActivityLog
    only, never to the timeline (and the customer's request text is never copied).
    `expected_status` / `expected_paid` (what the screen showed) are compared under the lock:
    a mismatch raises `StaleOrder`. `expected_paid=Decimal("0")` is the "it looked unpaid" check
    of the `/act/` path that skips the confirm page (the view then sends the owner to confirm)."""
    text = _reason(reason)
    order_id = order if isinstance(order, int) else order.pk
    with _flag_if_overpaid(order_id), transaction.atomic():
        locked = lock_order(order_id)
        who = fresh_actor(actor)
        if locked.channel == Channel.STORE and locked.status == S.NEW and locked.needs_review:
            # plan-024: PayPal may hold money for a flagged counter sale
            fresh_actor(who, owner_only=True, what="Cancelling a flagged counter sale")
        _check_still(locked, status=expected_status, paid=expected_paid)
        was_open = cancel_request_is_open(locked)
        if from_request and not was_open:
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        apply_transition(locked, S.CANCELLING, who, reason=text)
        if was_open:
            _close_request(locked, CancelRequestOutcome.APPROVED)
            add_event(locked, "cancel_request_approved", actor=who)
        hooks.fire_void_open_attempts(locked, "cancelling")
        if locked.channel == Channel.STORE:  # plan-024: the counter QR dies with the sale
            _end_pay_token(locked)
        log(who, "order.cancelling", locked, {"note": note.strip()[:300]} if note.strip() else {})
        try_finish_cancel(locked)
        return locked


def finish_cancel(order: Order | int) -> Order:
    """Cancelling -> Cancelled when nothing is paid and no refund is pending (V15)."""
    order_id = order if isinstance(order, int) else order.pk
    with _flag_if_overpaid(order_id), transaction.atomic():
        locked = lock_order(order_id)
        if not try_finish_cancel(locked):
            raise TransitionRefused(
                Msg(gettext_noop("The money on this order is not refunded yet."))
            )
        return locked


def abort_cancel(
    order: Order | int,
    *,
    actor: Actor,
    reason: str,
    expected_status: str | None = None,
    expected_paid: Decimal | None = None,
) -> Order:
    """Owner only: Cancelling -> where it was (V12), only while no ledger row was written since
    the cancel started. `expected_status` / `expected_paid`: `StaleOrder` on a mismatch."""
    text = _reason(reason)
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor, owner_only=True, what="Aborting a cancel")
        _check_still(locked, status=expected_status, paid=expected_paid)
        target = locked.previous_status
        if locked.status != S.CANCELLING or target not in (S.NEW, S.CONFIRMED):
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        if target == S.NEW and locked.payment_option in ("B", "C"):
            _require_manual_confirm()  # the order would wait for a button that is gone (R1-3)
        expires = expiry_window(locked) if target == S.NEW else None
        apply_transition(
            locked, target, who, reason=text, event_type="cancel_aborted", expires_at=expires
        )
        if locked.cancel_request_outcome == CancelRequestOutcome.APPROVED:
            # the cancel had closed the customer's request: it is open again (R4)
            locked.cancel_request_closed_at = None
            locked.cancel_request_outcome = CancelRequestOutcome.NONE
            locked.save(update_fields=["cancel_request_closed_at", "cancel_request_outcome"])
        log(who, "order.cancel_aborted", locked, {})
        return locked


def switch_to_c(
    order: Order | int,
    *,
    actor: Actor,
    reason: str,
    expected_status: str | None = None,
    expected_paid: Decimal | None = None,
) -> Order:
    """Owner only (V17): a New A / B order becomes pay-later (C) when D1 still holds (Pickup, or
    Express with the CAP in express ∩ cod). Verified and the pay-later limit may be overridden.
    `expected_status` / `expected_paid`: `StaleOrder` on a mismatch."""
    text = _reason(reason)
    with transaction.atomic():
        locked = lock_order(order)
        who = fresh_actor(actor, owner_only=True, what="Switching to pay-later")
        _check_still(locked, status=expected_status, paid=expected_paid)
        forbid_own_order(locked, who)
        if (
            locked.channel == Channel.STORE
            or locked.status != S.NEW
            or locked.payment_option not in ("A", "B")
        ):
            raise TransitionRefused(Msg(gettext_noop("This status change is not allowed.")))
        live = shop_selectors.get_settings()
        if not (live.option_c_enabled and live.manual_confirm_enabled):
            raise TransitionRefused(Msg(gettext_noop("Pay-later is turned off in Settings.")))
        if (
            rules.delivery_reason(
                locked.delivery_method or "", locked.addr_cap, settings_snapshot()
            )
            is not None
        ):
            raise TransitionRefused(
                Msg(gettext_noop("Pay-later is not available for this delivery."))
            )
        if hooks.fire_has_payment_in_flight(locked):
            raise PaymentInFlight(Msg(gettext_noop("A payment is being processed.")))
        hooks.fire_void_open_attempts(locked, "switched_to_c")
        before = locked.payment_option
        locked.payment_option = "C"
        locked.expires_at = timezone.now() + timedelta(
            hours=shop_selectors.get_settings().c_expiry_hours
        )
        locked.save(update_fields=["payment_option", "expires_at"])
        add_event(
            locked,
            "option_switched",
            actor=who,
            reason=text,
            data={"from": before, "to": "C"},
        )
        log(who, "order.option_switched", locked, {"from": before, "to": "C", "reason": text[:200]})
        return locked
