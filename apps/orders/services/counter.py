"""Counter sale (V27, BRD 02 §8): an order created already Delivered, channel `store`.

One transaction: price, the Order row, then ONE `lock_stock` and `sell_unreserved` (units held by
other orders are never touched), the cost rows, exactly one non-PayPal payment equal to the
total, `on_delivered`. The screen is plan-008; coupon and offers are no-op seams now.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import User
from apps.stock.models import MAX_QTY
from apps.stock.services import reservations

from .. import hooks, pricing_providers
from ..errors import Msg, PermissionDeniedError, QuoteRefused
from ..models import MAX_LINE_UNITS, MAX_MONEY, Order, OrderStatus
from ..pricing import QuoteItem, quote
from ..selectors import build_context
from ._common import actor_role, add_event, fresh_actor, log, stock_for
from ._lines import create_lines
from .ledger import insert_staff_payment, parse_method, parse_reference
from .lifecycle import record_costs

COUNTER_PROVIDERS = tuple(
    p for p in pricing_providers.DEFAULT_PROVIDERS if p.name in ("base", "offer", "coupon")
)


@dataclass(frozen=True)
class CounterPayment:
    method: str
    reference: str = ""


def create_counter_sale(
    lines: Sequence[QuoteItem],
    payment: CounterPayment,
    *,
    actor: User,
    customer: User | None = None,
    coupon: object | None = None,
) -> Order:
    if actor_role(actor) not in ("staff", "owner"):
        raise ValueError("a counter sale needs a staff or owner user")
    if coupon is not None:
        raise NotImplementedError("coupons arrive with plan-011")
    if customer is not None:
        fresh_actor(actor, owner_only=True, what="Linking a counter sale to a customer")
        same_email = (customer.email or "").lower() == (actor.email or "").lower()
        if customer.pk == actor.pk or same_email:
            raise PermissionDeniedError(
                Msg(gettext_noop("You cannot do this on your own order; ask a colleague."))
            )
    staff_method = parse_method(payment.method)
    reference = parse_reference(staff_method, payment.reference)
    items = tuple(lines)
    ctx = build_context(items, delivery_method="pickup", cap="", payment_option="A")
    # Availability is decided under the lock by `sell_unreserved`, not by this early read, so the
    # quote sees "plenty" and prices every line.
    # A shop counter is not the online hoarding case, so the online caps are lifted to the DB limit.
    plenty = {k: replace(v, available=MAX_QTY) for k, v in ctx.variants.items()}
    roomy = replace(ctx.settings, max_line_qty=MAX_LINE_UNITS, max_order_units=MAX_LINE_UNITS)
    q = quote(items, replace(ctx, variants=plenty, settings=roomy), providers=COUNTER_PROVIDERS)
    codes = tuple(ln.error for ln in q.lines if ln.error)
    if not q.lines or codes or q.order_errors or not 0 < q.total < MAX_MONEY:
        raise QuoteRefused(
            Msg(gettext_noop("These items cannot be sold.")), codes=codes + q.order_errors
        )
    with transaction.atomic():
        who = fresh_actor(actor)
        now = timezone.now()
        order = Order.objects.create(
            channel="store",
            status=OrderStatus.DELIVERED,
            user=customer,
            subtotal=q.subtotal,
            savings=q.savings,
            coupon_discount=q.coupon_discount,
            shipping_fee=Decimal("0.00"),
            total=q.total,
            deposit_amount=Decimal("0.00"),
            delivered_at=now,
            created_by=who if isinstance(who, User) else None,
        )
        create_lines(order, q.lines, q.coupon_discount)
        stocks = stock_for(order)
        taken = reservations.sell_unreserved(
            [reservations.LineQty(ln.pk, ln.variant_id, ln.qty) for ln in order.lines.all()],
            stocks,
            user=who,
        )
        record_costs(order, taken)
        insert_staff_payment(order, staff_method, q.total, reference, who)
        add_event(order, "counter_sale", actor=who, to_status=OrderStatus.DELIVERED)
        log(who, "order.counter_sale", order, {"method": staff_method.value})
        hooks.fire_on_ledger_changed(order)
        hooks.fire_on_delivered(order)
        return order
