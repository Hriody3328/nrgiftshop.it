"""Payment mails (plan-006 F10), queued from the order timeline. Only QUEUED through `notify`
inside the caller's transaction: nothing here makes an HTTP call.

The first A payment and the B deposit keep plan-005's mails (`auto_confirmed` / `deposit_received`
in `orders.emails`), so only a balance payment and a PayPal refund get a mail from here. A refund
of a return part (plan-012) is covered by the return mail. A counter sale gets none (plan-024),
and `notify` itself drops an erased address.
"""

from typing import Any

from apps.notify.models import Channel
from apps.notify.services import notify
from apps.orders.models import Channel as OrderChannel
from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.paypal_events import PAYPAL_PAYMENT, PAYPAL_REFUND

from .models import RefundAttempt


def _queue(order: Order, template: str, event: OrderEvent, amount: Any) -> None:
    to = (order.email or "").strip().lower()
    if not to:
        return
    notify(
        template=template,
        channel=Channel.EMAIL,
        to_address=to,
        context={"number": order.number, "name": order.name, "amount": str(amount)},
        language=order.language,
        dedupe_key=f"order-{order.pk}-{event.type}-{event.pk}",
    )


def on_event(order: Order, event: OrderEvent) -> None:
    """The `orders.hooks.register_on_event` handler."""
    if order.channel == OrderChannel.STORE:  # plan-024: no customer mail for a counter sale
        return
    if event.type == PAYPAL_PAYMENT:
        if (event.data or {}).get("purpose") != "balance":
            return
        template = "payment_received"
    elif event.type == PAYPAL_REFUND:
        template = "order_refunded"
    else:
        return
    payment = Payment.objects.filter(pk=(event.data or {}).get("payment_id")).first()
    if payment is None:
        return
    if (
        event.type == PAYPAL_REFUND
        and RefundAttempt.objects.filter(payment=payment, return_part__isnull=False).exists()
    ):
        return
    _queue(order, template, event, payment.amount)
