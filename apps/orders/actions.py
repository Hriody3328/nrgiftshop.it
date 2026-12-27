"""Which buttons the portal shows on an order (plan-008 section 2.3, F03, F11).

Pure: no database, no cost model. The detail page and the deliveries card build an `ActionState`
from facts they already loaded and ask `available_actions`. The services stay the authority and
re-check everything under the order lock; this module only keeps the UI from offering a button the
service would refuse.

Overpaid orders (balance < 0): `needs_owner_correction(state)` is True. No money or movement action
(`pay`, `collect`, `deliver`, `ship`, `ready`) is offered to anyone; the page shows a banner and
the owner gets the money-panel link (reversal or a `correction` refund). `refuse` is hidden too:
`refuse_delivery` closes the balance with a credit and fails (`Overpaid`) while money is above the
total. `cancel` and the owner rows stay as they are. The services do not refuse `ship` / `ready` on
an overpaid order, so hiding those two is a policy of this module, not a mirror of the service.

A counter sale is read-only, except a held PayPal sale in New, which can be cancelled (plan-024);
one that is Delivered, Expired or Cancelled and holds too much money needs the owner's correction
too.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from .models import Channel, OrderStatus, PaymentOption

if TYPE_CHECKING:
    from .models import Order
    from .selectors import Balance

S = OrderStatus

CONFIRM = "confirm"
REJECT = "reject"
SHIP = "ship"
READY = "ready"
DELIVER = "deliver"
COLLECT = "collect"
PAY = "pay"
REFUSE = "refuse"
CANCEL = "cancel"
APPROVE_CANCEL = "approve_cancel"
DECLINE_CANCEL = "decline_cancel"
RETRACK = "retrack"
SWITCH_TO_C = "switch_to_c"
RESET_PIN = "reset_pin"
ABORT_CANCEL = "abort_cancel"
REMOVE_VERIFIED = "remove_verified"

ALL_ACTIONS = frozenset(
    {
        CONFIRM, REJECT, SHIP, READY, DELIVER, COLLECT, PAY, REFUSE, CANCEL, APPROVE_CANCEL,
        DECLINE_CANCEL, RETRACK, SWITCH_TO_C, RESET_PIN, ABORT_CANCEL, REMOVE_VERIFIED,
    }
)  # fmt: skip
# Owner only; each needs a fresh re-auth (S05) and goes through `/owner/<action>/`, never `/act/`.
OWNER_ONLY_ACTIONS = frozenset({SWITCH_TO_C, RESET_PIN, ABORT_CANCEL, REMOVE_VERIFIED})
# Staff and owner may not do these on their own order (`forbid_own_order`, plan-008 section 2.3).
_OWN_ORDER_GUARDED = frozenset(
    {CONFIRM, SHIP, READY, DELIVER, COLLECT, PAY, REFUSE, RETRACK, SWITCH_TO_C}
)
_OPEN_STATUSES = (S.NEW, S.CONFIRMED)
_OUT_STATUSES = (S.SHIPPED, S.READY_FOR_PICKUP)
_PAYABLE = (S.CONFIRMED, S.SHIPPED, S.READY_FOR_PICKUP)
PICKUP_LIVE = (S.NEW, S.CONFIRMED, S.READY_FOR_PICKUP, S.CANCELLING)  # not final
ZERO = Decimal("0.00")


@dataclass(frozen=True)
class ActionState:
    """Everything `available_actions` needs. All fields are plain values."""

    status: str
    channel: str  # "online" | "store"
    option: str  # payment option "A" | "B" | "C" | "" (counter orders)
    method: str  # delivery method "standard" | "express" | "pickup" | ""
    needs_review: bool
    paid: Decimal  # Balance.paid (all methods, no credits)
    balance: Decimal  # Balance.balance (negative = overpaid)
    in_flight: bool  # a PayPal capture or refund is running (payments hook)
    role: str  # "owner" | "staff"; anything else gets no action
    request_open: bool  # `selectors.cancel_request_is_open(order)`
    pin_blocked: bool  # pickup order with too many wrong PINs
    expired: bool  # a New order whose `expires_at` has passed (or is missing)
    deposit_in: bool  # verified PayPal net covers the deposit (option B)
    has_live_shipment: bool = False  # a live fulfilment shipment (the view passes it in)
    is_own_order: bool = False  # the viewer placed it or shares its email
    customer_verified: bool = False  # the order's customer account is Verified
    pay_later_delivery_ok: bool = False  # D1: pickup, or express with the CAP in express and cod
    ledger_since_cancel: bool = False  # a ledger row was written since the cancel started
    manual_confirm: bool = True  # Settings: off = no Confirm / Switch to pay-later button


def needs_owner_correction(state: ActionState) -> bool:
    """The order holds more money than it costs: only the owner can fix it (money panel)."""
    ended = (S.DELIVERED, S.EXPIRED, S.CANCELLED)
    if state.channel == Channel.STORE and state.status not in ended:
        return False
    return state.balance < 0


def warnings(state: ActionState) -> frozenset[str]:
    """Warnings to show next to an offered action. `cancel_request`: Ship / Ready is offered
    while the customer's cancel request is open (Q11)."""
    out: set[str] = set()
    if state.request_open:
        acts = available_actions(state)
        if SHIP in acts or READY in acts:
            out.add("cancel_request")
    return frozenset(out)


def available_actions(state: ActionState) -> frozenset[str]:
    """The action keys of section 2.3 that may be offered now to `state.role`."""
    s = state
    if s.role not in ("owner", "staff"):
        return frozenset()
    owner = s.role == "owner"
    if s.channel == Channel.STORE:  # read-only, except cancelling a held PayPal sale (plan-024)
        staff_may = s.paid == 0 and not s.needs_review
        cancellable = s.status == S.NEW and not s.in_flight and (owner or staff_may)
        return frozenset({CANCEL}) if cancellable else frozenset()
    out: set[str] = set()
    overpaid = s.balance < 0
    is_new = s.status == S.NEW
    is_open = s.status in _OPEN_STATUSES
    live = s.balance > 0  # something left to collect

    option_ok = (s.option == PaymentOption.B and s.deposit_in) or (
        s.option == PaymentOption.C and not s.expired
    )
    if is_new and option_ok and not s.needs_review and s.manual_confirm:
        out.add(CONFIRM)
    rejectable = s.option == PaymentOption.C and s.paid == 0 and not s.needs_review
    if is_new and rejectable and not s.in_flight:
        out.add(REJECT)

    if s.status == S.CONFIRMED and not s.needs_review and not overpaid:
        if s.method in ("standard", "express"):
            out.add(SHIP)
        elif s.method == "pickup":
            out.add(READY)

    if s.status in _OUT_STATUSES:
        if (
            not s.needs_review
            and not overpaid
            and s.balance == 0
            and not s.pin_blocked
            and not s.in_flight
        ):
            out.add(DELIVER)
        if live and not s.needs_review and not s.in_flight and not s.pin_blocked:
            out.add(COLLECT)
        if not s.in_flight and not overpaid:  # closing the balance of an overpaid order fails
            out.add(REFUSE)
    if s.status in _PAYABLE and live and not s.in_flight:
        out.add(PAY)

    if is_open and not s.in_flight and (owner or s.paid == 0):
        out.add(CANCEL)
        if s.request_open:
            out.add(APPROVE_CANCEL)
    if is_open and s.request_open:
        out.add(DECLINE_CANCEL)

    if s.status == S.SHIPPED and (s.has_live_shipment or s.method == "standard"):
        out.add(RETRACK)  # a Standard order whose label was cancelled has none: add one by hand

    if owner:
        if (
            is_new
            and s.option in (PaymentOption.A, PaymentOption.B)
            and s.pay_later_delivery_ok
            and s.manual_confirm
            and not s.in_flight
        ):
            out.add(SWITCH_TO_C)
        if s.method == "pickup" and s.status in PICKUP_LIVE:
            out.add(RESET_PIN)
        if s.status == S.CANCELLING and not s.in_flight and not s.ledger_since_cancel:
            out.add(ABORT_CANCEL)
        if s.customer_verified:
            out.add(REMOVE_VERIFIED)
    else:
        out -= OWNER_ONLY_ACTIONS

    if s.is_own_order:
        out -= _OWN_ORDER_GUARDED
    return frozenset(out)


def needs_owner_confirm(action: str, state: ActionState) -> bool:
    """True when `/act/` must send the actor to the owner confirm page (password first):
    the owner cancelling or approving a cancel on an order with money on it, the owner refusing a
    delivery that holds a deposit (the deposit outcome is the owner's call), and every row of
    `OWNER_ONLY_ACTIONS`. Staff never confirm: they cannot do those things at all."""
    if state.role != "owner":
        return False
    if action in OWNER_ONLY_ACTIONS:
        return True
    if action in (CANCEL, APPROVE_CANCEL, REFUSE):
        return state.paid != 0
    return False


def action_state(
    order: "Order",
    *,
    role: str,
    bal: "Balance",
    in_flight: bool,
    request_open: bool,
    manual_confirm: bool,
    has_live_shipment: bool = False,
    viewer: Any = None,
    customer_verified: bool = False,
    pay_later_delivery_ok: bool = False,
    pin_blocked: bool = False,
    ledger_since_cancel: bool = False,
    now: datetime | None = None,
) -> ActionState:
    """Build the state from a loaded order and its balance. `viewer` is the acting user (for the
    own-order guard, the same rule as `services._common.forbid_own_order`). No database access."""
    now = now or timezone.now()
    own = False
    if viewer is not None:
        order_email = (order.email or "").strip().lower()
        own = (order.user_id is not None and order.user_id == getattr(viewer, "pk", None)) or (
            bool(order_email)
            and order_email == (getattr(viewer, "email", "") or "").strip().lower()
        )
    return ActionState(
        status=order.status,
        channel=order.channel,
        option=order.payment_option or "",
        method=order.delivery_method or "",
        needs_review=order.needs_review,
        paid=bal.paid,
        balance=bal.balance,
        in_flight=in_flight,
        role=role,
        request_open=request_open,
        pin_blocked=pin_blocked,
        expired=order.status == S.NEW and (order.expires_at is None or order.expires_at <= now),
        deposit_in=order.deposit_amount > 0 and bal.paypal_net >= order.deposit_amount,
        has_live_shipment=has_live_shipment,
        is_own_order=own,
        customer_verified=customer_verified,
        pay_later_delivery_ok=pay_later_delivery_ok,
        ledger_since_cancel=ledger_since_cancel,
        manual_confirm=manual_confirm,
    )
