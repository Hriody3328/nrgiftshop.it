"""Delivered sales and return calls for the return tests (plan-012 A3a)."""

import uuid
from decimal import Decimal

from django.apps import apps
from django.db import transaction

from apps.accounts.models import User
from apps.catalogue.models import Product, Variant
from apps.orders import hooks
from apps.orders.models import (
    CustomerReturn,
    CustomerReturnLine,
    Order,
    OrderCredit,
    OrderLine,
    Payment,
    ReturnRefund,
)
from apps.orders.pin import pin_for
from apps.orders.pricing import QuoteItem
from apps.orders.selectors import balance
from apps.orders.services import lifecycle, returns_refund
from apps.orders.services._common import lock_order
from apps.orders.services.counter import CounterPayment, create_counter_sale
from apps.orders.services.returns import LineAsk, create_return
from apps.orders.services.returns_receive import receive_return
from apps.orders.services.returns_refund import RefundPlan, start_return_refund

from .svc import D, confirmed_c, paypal_in, place, stock_up


def delivered_online(owner: User, staff: User, variant: Variant, qty: int = 3) -> Order:
    """A delivered online pickup order with an email."""
    stock_up(owner, variant, qty + 5)
    order = confirmed_c(owner, staff, variant, qty=qty)
    lifecycle.ready(order, actor=staff)
    order.refresh_from_db()
    lifecycle.collect_and_deliver(
        order,
        actor=staff,
        method="cash",
        amount=D(order.total),
        pin=pin_for(order.pk, order.pin_version),
    )
    order.refresh_from_db()
    return order


def counter_sale(owner: User, staff: User, variant: Variant, qty: int = 2) -> Order:
    stock_up(owner, variant, qty + 5)
    return create_counter_sale([QuoteItem(variant.pk, qty)], CounterPayment("cash"), actor=staff)


def line_of(order: Order) -> OrderLine:
    return OrderLine.objects.get(order=order)


def not_returnable(variant: Variant) -> None:
    Product.objects.filter(pk=variant.product_id).update(returnable=False)


def make_return(
    order: Order, actor: User, qty: int = 1, **kw: object
) -> tuple[CustomerReturn, bool]:
    values: dict = {
        "actor": actor,
        "entry_key": uuid.uuid4(),
        "order_id": order.pk,
        "lines": [LineAsk(line_of(order).pk, qty)],
        "reason": "changed_mind",
    }
    values.update(kw)
    return create_return(**values)


# --- receive and refund (plan-012 A3b) -----------------------------------------------------------
def paypal_delivered(owner: User, staff: User, variant: Variant, qty: int = 3) -> Order:
    """A delivered online pickup order paid in full through PayPal."""
    stock_up(owner, variant, qty + 5)
    order = place((variant, qty), option="A", delivery="pickup").order
    paypal_in(order, order.total)
    lifecycle.ready(order, actor=staff)
    order.refresh_from_db()
    lifecycle.deliver(order, actor=staff, pin=pin_for(order.pk, order.pin_version))
    order.refresh_from_db()
    return order


def receive(ret: CustomerReturn, actor: User, back: int = 1, damaged: int = 0) -> CustomerReturn:
    line = CustomerReturnLine.objects.get(customer_return=ret)
    return receive_return(ret.pk, actor=actor, counts={line.pk: (back, damaged)})


def received_return(
    order: Order, owner: User, qty: int = 1, back: int | None = None, damaged: int = 0, **kw: object
) -> CustomerReturn:
    ret = make_return(order, owner, qty=qty, **kw)[0]
    return receive(ret, owner, qty - damaged if back is None else back, damaged)


def rows_of(order: Order, method: str) -> list[Payment]:
    return list(Payment.objects.filter(order=order, kind="payment", method=method).order_by("id"))


def no_paypal(row: Payment) -> Decimal:
    raise AssertionError("no PayPal row was expected")


def refund(
    ret: CustomerReturn,
    actor: User,
    total: str | Decimal,
    alloc: dict[int, Decimal],
    **kw: object,
) -> RefundPlan:
    ret.refresh_from_db()
    values: dict = {
        "actor": actor,
        "total": D(total),
        "shipping": False,
        "allocations": alloc,
        "expected_paid": balance(ret.order).paid,
        "expected_goods_value": ret.goods_value,
        "form_key": uuid.uuid4(),
        "paypal_left": lambda row: row.amount,
    }
    values.update(kw)
    return start_return_refund(ret.pk, **values)


def gate_row(part: ReturnRefund) -> tuple[Payment, OrderCredit]:
    """The rows the PayPal gate writes for a completed refund. Raw, like `svc.paypal_row`: only
    `apps.payments` may import the PayPal ledger writer (import-linter)."""
    order = part.customer_return.order
    row = Payment.objects.create(
        order=order,
        kind="refund",
        method="paypal",
        amount=part.amount,
        paypal_refund_id=uuid.uuid4().hex[:30],
        related_payment_id=part.source_payment_id,
    )
    credit = OrderCredit.objects.create(order=order, amount=part.amount, reason="paypal refund")
    return row, credit


def settle(part: ReturnRefund) -> ReturnRefund:
    """What the payments sync does once the gate booked the refund."""
    order = part.customer_return.order
    with transaction.atomic():
        locked = lock_order(order.pk)
        row, credit = gate_row(part)
        hooks.fire_on_ledger_changed(locked)
        return returns_refund.settle_paypal_part(
            locked, part.pk, refund_payment_id=row.pk, credit_id=credit.pk
        )


def fail(part: ReturnRefund) -> ReturnRefund:
    with transaction.atomic():
        locked = lock_order(part.customer_return.order_id)
        return returns_refund.fail_paypal_part(locked, part.pk)


def attempt(part: ReturnRefund, status: str) -> None:
    """A refund attempt of payments, by model lookup (orders never imports payments)."""
    extra = {}
    if status == "completed":
        row, _credit = gate_row(part)
        extra = {"payment": row}
    apps.get_model("payments", "RefundAttempt").objects.create(
        order_id=part.customer_return.order_id,
        capture_id=part.source_payment_id,
        amount=part.amount,
        reason="return",
        return_part=part,
        status=status,
        **extra,
    )
