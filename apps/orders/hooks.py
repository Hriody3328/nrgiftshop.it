"""Plug-in points for plan-006 and later plans (V16). `orders` never imports `payments`:
the higher app registers handlers in its own `AppConfig.ready()`.

Every `fire_*` runs under the Order row lock of the calling service, inside its transaction.
"""

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .models import Order, OrderEvent

InFlight = Callable[["Order"], bool]
InFlightIds = Callable[[Iterable[int]], set[int]]
Void = Callable[["Order", str], None]
OrderHook = Callable[["Order"], None]
OnEvent = Callable[["Order", "OrderEvent"], None]
GoLiveCheck = Callable[[], list[str]]
ShipCheck = Callable[["Order"], None]
MailExtras = Callable[["Order", "OrderEvent"], dict[str, str]]
DetailsEditCheck = Callable[["Order"], None]

_in_flight: list[InFlight] = []
_in_flight_ids: list[InFlightIds] = []
_void: list[Void] = []
_ledger_changed: list[OrderHook] = []
_delivered: list[OrderHook] = []
_reversal: list[OrderHook] = []
_on_event: list[OnEvent] = []
_go_live: list[GoLiveCheck] = []
_ship_check: list[ShipCheck] = []
_mail_extras: list[MailExtras] = []
_details_edit_check: list[DetailsEditCheck] = []


def _add(registry: list, fn: Callable) -> None:
    if fn not in registry:
        registry.append(fn)


def register_has_payment_in_flight(fn: InFlight) -> None:
    _add(_in_flight, fn)


def register_in_flight_ids(fn: InFlightIds) -> None:
    """The bulk twin of `register_has_payment_in_flight`: one query for many orders (lists)."""
    _add(_in_flight_ids, fn)


def register_void_open_attempts(fn: Void) -> None:
    _add(_void, fn)


def register_on_ledger_changed(fn: OrderHook) -> None:
    _add(_ledger_changed, fn)


def register_on_delivered(fn: OrderHook) -> None:
    _add(_delivered, fn)


def register_on_reversal(fn: OrderHook) -> None:
    _add(_reversal, fn)


def register_on_event(fn: OnEvent) -> None:
    _add(_on_event, fn)


def register_go_live_check(fn: GoLiveCheck) -> None:
    _add(_go_live, fn)


def register_ship_check(fn: ShipCheck) -> None:
    """Register a guard `lifecycle.ship` runs under the order lock. It raises `TransitionRefused`
    (or a subclass) to refuse the move to Shipped; returning means "no objection"."""
    _add(_ship_check, fn)


def register_details_edit_check(fn: DetailsEditCheck) -> None:
    """Register a guard `details.edit_details` runs under the order lock (plan-022 R1-14). It
    raises `TransitionRefused` to refuse the edit (e.g. a carrier label holds the old address)."""
    _add(_details_edit_check, fn)


def register_mail_extras(fn: MailExtras) -> None:
    """Register a function that adds context keys to a customer mail (e.g. tracking data)."""
    _add(_mail_extras, fn)


def fire_has_payment_in_flight(order: "Order") -> bool:
    """True when any handler says a PayPal attempt is approved or pending. Default False."""
    return any(fn(order) for fn in list(_in_flight))


def fire_in_flight_ids(order_ids: Iterable[int]) -> set[int]:
    """The ids (of `order_ids`) with a payment in flight, merged over every bulk handler. Not
    under a lock: for display only, the services re-check per order."""
    ids = list(order_ids)
    found: set[int] = set()
    if not ids:
        return found
    for fn in list(_in_flight_ids):
        found |= fn(ids)
    return found


def fire_void_open_attempts(order: "Order", reason: str) -> None:
    for fn in list(_void):
        fn(order, reason)


def fire_on_ledger_changed(order: "Order") -> None:
    for fn in list(_ledger_changed):
        fn(order)


def fire_on_delivered(order: "Order") -> None:
    for fn in list(_delivered):
        fn(order)


def fire_on_reversal(order: "Order") -> None:
    for fn in list(_reversal):
        fn(order)


def fire_on_event(order: "Order", event: "OrderEvent") -> None:
    """Called by `add_event` for every timeline row. Handlers only queue (no HTTP)."""
    for fn in list(_on_event):
        fn(order, event)


def fire_ship_check(order: "Order") -> None:
    """Run every ship check; the first one that raises refuses the shipment (nothing is caught)."""
    for fn in list(_ship_check):
        fn(order)


def fire_details_edit_check(order: "Order") -> None:
    """Run every details-edit check; the first one that raises refuses the edit."""
    for fn in list(_details_edit_check):
        fn(order)


def fire_mail_extras(order: "Order", event: "OrderEvent") -> dict[str, str]:
    """The merged extras of every handler, in registration order: a later handler wins on a
    duplicate key. Handlers must be read-only (no HTTP, no writes)."""
    extras: dict[str, str] = {}
    for fn in list(_mail_extras):
        extras.update(fn(order, event))
    return extras


def fire_go_live_checks() -> list[str]:
    """The go-live gaps (V28) every registered check reports; empty when all pass."""
    gaps: list[str] = []
    for fn in list(_go_live):
        gaps.extend(fn())
    return gaps


def has_go_live_checks() -> bool:
    return bool(_go_live)


def has_in_flight_handlers() -> bool:
    return bool(_in_flight) and bool(_void)


_REGISTRIES: tuple[list[Any], ...] = (
    _in_flight,
    _void,
    _ledger_changed,
    _delivered,
    _reversal,
    _on_event,
    _go_live,
    _ship_check,
    _mail_extras,
    _in_flight_ids,  # tests index the older registries by position: new ones go last
    _details_edit_check,
)


def registered_hooks() -> tuple[list, ...]:
    """For tests: snapshot (copies) of every registry."""
    return tuple(list(r) for r in _REGISTRIES)


def restore_hooks(saved: tuple[list, ...]) -> None:
    """For tests."""
    for registry, items in zip(_REGISTRIES, saved, strict=True):
        registry[:] = items


def clear_hooks() -> None:
    """For tests: pair it with `registered_hooks()` / `restore_hooks()`."""
    for registry in _REGISTRIES:
        registry.clear()
