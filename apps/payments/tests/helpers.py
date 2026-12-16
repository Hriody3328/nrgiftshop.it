"""Builders for the payments tests: real placed orders, attempts through the real services, and
PayPal answers scripted on the fake client."""

from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.orders import hooks as order_hooks
from apps.orders.models import Order
from apps.orders.services import lifecycle
from apps.orders.tests.svc import confirmed_c, make_customer, place
from apps.payments.models import PaymentAttempt
from apps.payments.services import attempts
from apps.payments.services.attempts import Access
from integrations.paypal.fake import (
    FakePayPalClient,
    completed_capture,
    completed_order,
    order_json,
)

D = Decimal


def new_a(stocked, **kw: Any) -> Order:
    return place((stocked, 2), option="A", **kw).order  # total 55.90


def new_b(stocked, **kw: Any) -> Order:
    """B needs a pickup order of a registered customer (plan-005 rules)."""
    kw.setdefault("user", make_customer())
    return place((stocked, 2), option="B", delivery="pickup", ip="ip-b", **kw).order


def balance_order(owner, staff, stocked, *, ready: bool = False) -> Order:
    """A Confirmed (or Ready) pay-later order with a balance of 50.00."""
    order = confirmed_c(owner, staff, stocked)
    if ready:
        order = lifecycle.ready(order, actor=staff)
    return order


def start(
    order: Order, purpose: str = "full", *, access: Access = Access.VIEW, **kw: Any
) -> PaymentAttempt:
    """create_attempt through the service (fake PayPal creates the order); returns the attempt."""
    paypal_id = attempts.create_attempt(order.number, purpose, access=access, **kw)
    return PaymentAttempt.objects.get(paypal_order_id=paypal_id)


def capture_json(att: PaymentAttempt, capture_id: str = "CAP1", **kw: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": capture_id,
        "amount": f"{att.amount:.2f}",
        "custom_id": str(att.public_id),
        "invoice_id": att.invoice_id,
        "order_id": att.paypal_order_id,
    }
    values.update(kw)
    return completed_capture(**values)


def script_paid(att: PaymentAttempt, capture_id: str = "CAP1", **kw: Any) -> None:
    """The capture call returns the capture id; the gate then GETs the capture."""
    FakePayPalClient.script(
        "capture_order",
        completed_order(
            order_id=att.paypal_order_id or "",
            capture_id=capture_id,
            amount=f"{att.amount:.2f}",
            custom_id=str(att.public_id),
            invoice_id=att.invoice_id,
        ),
    )
    FakePayPalClient.script("get_capture", capture_json(att, capture_id, **kw))


def approved_order(att: PaymentAttempt, **kw: Any) -> dict[str, Any]:
    return order_json(
        id=att.paypal_order_id or "",
        status="APPROVED",
        amount=f"{att.amount:.2f}",
        custom_id=str(att.public_id),
        invoice_id=att.invoice_id,
        **kw,
    )


class HookSpy:
    """Counts `on_ledger_changed` / `on_reversal` calls (and keeps the real handlers)."""

    def __init__(self) -> None:
        self.ledger = 0
        self.reversal = 0
        self.saved = order_hooks.registered_hooks()
        order_hooks.register_on_ledger_changed(self._ledger)
        order_hooks.register_on_reversal(self._reversal)

    def _ledger(self, order: Order) -> None:
        self.ledger += 1

    def _reversal(self, order: Order) -> None:
        self.reversal += 1

    def close(self) -> None:
        order_hooks.restore_hooks(self.saved)


def now() -> Any:
    return timezone.now()
