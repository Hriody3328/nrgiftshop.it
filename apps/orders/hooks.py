"""Plug-in points for plan-006 and later plans (V16). `orders` never imports `payments`:
the higher app registers handlers in its own `AppConfig.ready()`.

Every `fire_*` runs under the Order row lock of the calling service, inside its transaction.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .models import Order, OrderEvent

InFlight = Callable[["Order"], bool]
Void = Callable[["Order", str], None]
OrderHook = Callable[["Order"], None]
OnEvent = Callable[["Order", "OrderEvent"], None]
GoLiveCheck = Callable[[], list[str]]

_in_flight: list[InFlight] = []
_void: list[Void] = []
_ledger_changed: list[OrderHook] = []
_delivered: list[OrderHook] = []
_reversal: list[OrderHook] = []
_on_event: list[OnEvent] = []
_go_live: list[GoLiveCheck] = []


def _add(registry: list, fn: Callable) -> None:
    if fn not in registry:
        registry.append(fn)


def register_has_payment_in_flight(fn: InFlight) -> None:
    _add(_in_flight, fn)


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


def fire_has_payment_in_flight(order: "Order") -> bool:
    """True when any handler says a PayPal attempt is approved or pending. Default False."""
    return any(fn(order) for fn in list(_in_flight))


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
