"""Builders for the plan-024 tests. `orders` never imports `payments`, so a capture is what the
gate does after its checks (`record_verified_capture` under the Order lock) and the payments
hooks are stood in for. The gate itself is tested with the payments tests."""

from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.db import transaction

from apps.orders import hooks
from apps.orders.models import Order, Payment
from apps.orders.pricing import QuoteItem
from apps.orders.services import counter_paypal, ledger_paypal
from apps.orders.services._common import lock_order


def hold(actor: Any, *pairs: tuple[Any, int], **kw: Any) -> Order:
    kw.setdefault("sale_key", uuid4().hex)
    items = [QuoteItem(variant.pk, qty) for variant, qty in pairs]
    return counter_paypal.hold_counter_sale(items, actor=actor, **kw).order


def capture(order: Order, amount: Decimal | str | None = None) -> Payment:
    """A verified PayPal capture of the order (default: its total), in one transaction."""
    with transaction.atomic():
        locked = lock_order(order.pk)
        return ledger_paypal.record_verified_capture(
            locked,
            capture_id=uuid4().hex[:30],
            amount=locked.total if amount is None else Decimal(amount),
            fee=None,
            net=None,
            purpose="full",
        )


def payments(order: Order) -> list[tuple[str, str]]:
    return list(Payment.objects.filter(order=order).values_list("kind", "method"))


class PayPalHooks:
    """Stand-in payment attempts: `busy` orders have a capture in flight, `voided` records every
    `void_open_attempts` call. Call `close()` afterwards."""

    def __init__(self) -> None:
        self.busy: set[int] = set()
        self.voided: list[tuple[int, str]] = []
        self.saved = hooks.registered_hooks()
        hooks.register_has_payment_in_flight(self._busy)
        hooks.register_void_open_attempts(self._void)

    def _busy(self, order: Order) -> bool:
        return order.pk in self.busy

    def _void(self, order: Order, reason: str) -> None:
        self.voided.append((order.pk, reason))

    def close(self) -> None:
        hooks.restore_hooks(self.saved)
