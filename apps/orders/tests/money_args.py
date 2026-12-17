"""Test helper: the live money-panel guard arguments (plan-008 R1) for a ledger call.

`panel(order)` for a credit, `panel(payment_row)` for a refund or reversal (adds
`expected_row_left`). Each call gets a fresh `form_key`, like a fresh GET of the form."""

from decimal import Decimal
from typing import Any
from uuid import uuid4

from apps.orders.models import Order, Payment
from apps.orders.selectors import balance
from apps.orders.services.ledger import _row_left


def panel(target: Order | Payment | int) -> dict[str, Any]:
    """An int is a payment id."""
    if isinstance(target, int):
        target = Payment.objects.get(pk=target)
    if isinstance(target, Payment):
        order = Order.objects.get(pk=target.order_id)
        extra: dict[str, Decimal] = {"expected_row_left": _row_left(target)}
    else:
        order = Order.objects.get(pk=target.pk)
        extra = {}
    live = balance(order)
    return {
        "expected_balance": live.balance,
        "expected_paid": live.paid,
        "form_key": uuid4(),
        **extra,
    }
