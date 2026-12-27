"""The orders privacy section (plan-007 §2.17, rank 10, first). Erasure anonymises the contact
and address columns; money columns, payments, credits and events are never touched (legal
records). Blockers keep the data while money or a delivery is still open."""

from datetime import timedelta
from typing import Any

from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.accounts import privacy_services as ps
from apps.accounts.privacy import Subject, iso
from apps.core.privacy import ERASED_DOMAIN
from apps.notify.models import NotificationOutbox
from apps.shop import selectors as shop_selectors

from . import hooks
from .models import (
    Channel,
    CustomerReturn,
    Order,
    OrderDetailChange,
    OrderEvent,
    OrderLine,
    OrderStatus,
    Payment,
    PaymentKind,
    PaymentMethod,
    ReturnStatus,
)
from .models_cart import Cart
from .selectors import balance
from .services.placement import lock_placement_keys
from .tokens import DONE_STATUSES

RANK = 10
_DONE = DONE_STATUSES
_NO_MONEY_BACK = {OrderStatus.CANCELLED, OrderStatus.EXPIRED, OrderStatus.REJECTED}
_FINAL_RETURNS = (ReturnStatus.REJECTED, ReturnStatus.REFUNDED, ReturnStatus.CLOSED)


def subject_orders(s: Subject) -> QuerySet[Order]:
    """The user's orders plus unlinked guest orders placed with the subject's verified email."""
    guest = Q(user__isnull=True, channel=Channel.ONLINE, email__in=list(s.emails))
    # a counter sale with a typed email (plan-022 AC10); a store order with none stays out
    walk_in = Q(user__isnull=True, channel=Channel.STORE, email__in=list(s.emails))
    return Order.objects.filter(Q(user_id=s.user_id) | guest | walk_in)


def _typed_only(order: Order) -> bool:
    """An unlinked counter sale found only by a typed (never verified) email."""
    return order.user_id is None and order.channel == Channel.STORE


def _refund_chosen(order: Order) -> bool:
    """A refused delivery whose owner chose to refund the deposit (`data.deposit == "refund"`)."""
    return OrderEvent.objects.filter(
        order_id=order.pk, type="delivery_refused", data__deposit="refund"
    ).exists()


class OrdersSection:
    key = "orders"
    rank = RANK

    def lock(self, s: Subject) -> None:
        lock_placement_keys(user_id=s.user_id, emails=s.emails)  # step 0, first
        ids = list(
            subject_orders(s).select_for_update().order_by("id").values_list("pk", flat=True)
        )
        s.captured["order_ids"] = ids  # later sections use this, not a re-query (L1)

    def blockers(self, s: Subject) -> list[str]:
        now = timezone.now()
        # an order can be returned for as long as the shop's window says (plan-012)
        wait = max(ps.ERASURE_WAIT_DAYS, shop_selectors.get_settings().return_window_days)
        window = now - timedelta(days=wait)
        found: set[str] = set()
        orders = list(subject_orders(s))
        for order in orders:
            if _typed_only(order):  # no open money: the erase still blanks it
                if order.status not in _DONE:  # plan-024: but not while the sale is open
                    found.add("open_order")
                continue
            if order.status not in _DONE:
                found.add("open_order")
            if order.needs_review:
                found.add("under_review")
            if order.delivered_at is not None and order.delivered_at > window:
                found.add("return_window")
            if hooks.fire_has_payment_in_flight(order):
                found.add("payment_in_flight")
            b = balance(order)
            held = (
                b.balance < 0
                or (order.status in _NO_MONEY_BACK and b.paid > 0)
                or (
                    order.status == OrderStatus.DELIVERY_REFUSED
                    and b.paid > 0
                    and _refund_chosen(order)
                )
            )
            if held:
                found.add("money_held")
            delivered = order.status in (OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED)
            if delivered and b.balance > 0:
                found.add("money_due")
        hold = now - timedelta(days=ps.ERASURE_PAYPAL_HOLD_DAYS)
        if Payment.objects.filter(
            order_id__in=[o.pk for o in orders if not _typed_only(o)],
            method=PaymentMethod.PAYPAL,
            kind=PaymentKind.PAYMENT,
            created_at__gt=hold,
        ).exists():
            found.add("paypal_claim_window")
        mine = [o.pk for o in orders if not _typed_only(o)]
        if (
            CustomerReturn.objects.filter(order_id__in=mine)
            .exclude(status__in=_FINAL_RETURNS)
            .exists()
        ):
            found.add("open_return")
        return [c for c in ps.BLOCKER_CODES if c in found]

    def export(self, s: Subject) -> dict[str, Any]:
        out: list[dict[str, Any]] = []
        qs = subject_orders(s).prefetch_related(
            "lines",
            "payments",
            "credits",
            "events",
            "detail_changes",
            "tax_free_records",
            "returns__lines__order_line",
        )
        for o in qs.order_by("id"):
            if _typed_only(o):
                # the email was typed at the counter and never verified: whoever knows it could
                # ask for the data, so only what the typist could already see by the receipt
                out.append(
                    {
                        "number": o.number,
                        "created_at": iso(o.created_at),
                        "total": str(o.total),
                        "lines": [
                            {
                                "product": ln.product_name_it,
                                "variant": ln.variant_label_it,
                                "qty": ln.qty,
                                "unit_price": str(ln.unit_price),
                            }
                            for ln in o.lines.all()
                        ],
                    }
                )
                continue
            b = balance(o)
            out.append(
                {
                    "number": o.number,
                    "channel": o.channel,
                    "status": o.status,
                    "created_at": iso(o.created_at),
                    "delivered_at": iso(o.delivered_at),
                    "language": o.language,
                    "email": o.email,
                    "name": o.name,
                    "phone": o.phone,
                    "address": {
                        "recipient": o.addr_recipient,
                        "street": o.addr_street,
                        "cap": o.addr_cap,
                        "city": o.addr_city,
                        "province": o.addr_province,
                        "phone": o.addr_phone,
                        "notes": o.addr_notes,
                    },
                    "delivery_method": o.delivery_method,
                    "payment_option": o.payment_option,
                    "money": {
                        "subtotal": str(o.subtotal),
                        "savings": str(o.savings),
                        "coupon_code": o.coupon_code,
                        "coupon_discount": str(o.coupon_discount),
                        "shipping_fee": str(o.shipping_fee),
                        "total": str(o.total),
                        "deposit_amount": str(o.deposit_amount),
                        "credits": str(b.credits),
                        "paid": str(b.paid),
                        "balance": str(b.balance),
                    },
                    "lines": [
                        {
                            "product": ln.product_name_it,
                            "variant": ln.variant_label_it,
                            "sku": ln.sku,
                            "qty": ln.qty,
                            "unit_price": str(ln.unit_price),
                            "gift_note": ln.gift_note,
                            "gift_wrap": ln.gift_wrap,
                        }
                        for ln in o.lines.all()
                    ],
                    "payments": [
                        {
                            "kind": p.kind,
                            "method": p.method,
                            "amount": str(p.amount),
                            "at": iso(p.created_at),
                        }
                        for p in o.payments.all()
                    ],
                    "credits": [
                        {"amount": str(c.amount), "at": iso(c.created_at)} for c in o.credits.all()
                    ],
                    "events": [
                        {
                            "type": e.type,
                            "from_status": e.from_status,
                            "to_status": e.to_status,
                            "at": iso(e.at),
                        }
                        for e in o.events.all()
                    ],
                    "detail_changes": [
                        {"field": c.field, "old": c.old, "new": c.new, "at": iso(c.at)}
                        for c in o.detail_changes.all()
                    ],
                    "returns": [
                        {
                            "number": r.number,
                            "status": r.status,
                            "reason": r.reason,
                            "created_at": iso(r.created_at),
                            "finished_at": iso(r.finished_at),
                            "your_note": r.customer_note,
                            "staff_note": r.staff_note,
                            "rejected_because": r.decision_reason
                            if r.status == ReturnStatus.REJECTED
                            else "",
                            "items": [
                                {"product": ln.order_line.product_name_it, "qty": ln.qty}
                                for ln in r.lines.all()
                            ],
                        }
                        for r in o.returns.all()
                    ],
                    # plan-023: information only; the operator ties the number to a passport
                    "tax_free": [
                        {
                            "operator": r.operator_other or r.operator,
                            "form_number": r.form_number,
                            "state": r.state,
                            "created_at": iso(r.created_at),
                            "validated_at": iso(r.validated_at),
                            "cancelled_at": iso(r.cancelled_at),
                        }
                        for r in o.tax_free_records.all()
                    ],
                }
            )
        return {"orders": out}

    def erase(self, s: Subject) -> dict[str, int]:
        orders = list(subject_orders(s).order_by("id"))
        for o in orders:
            hooks.fire_void_open_attempts(o, "erased")  # under the order lock (lock())
            fields: dict[str, Any] = {
                "name": "",
                "phone": "",
                "addr_recipient": "",
                "addr_street": "",
                "addr_city": "",
                "addr_phone": "",
                "addr_notes": "",
                "access_token_hash": "",
                "token_expires_at": None,
                "pay_token_hash": "",
                "pay_token_expires_at": None,
                "pay_token_used_at": None,
                "cancel_request_reason": "",
                "placed_ip_key": "",
                "placed_session_hash": "",
            }
            if o.email is not None:  # store orders keep NULL
                fields["email"] = f"erased-{o.pk}{ERASED_DOMAIN}"  # 0006 trigger form
            Order.objects.filter(pk=o.pk).update(**fields)
        ids = [o.pk for o in orders]
        lines = (
            OrderLine.objects.filter(order_id__in=ids).exclude(gift_note="").update(gift_note="")
        )
        changes = (
            OrderDetailChange.objects.filter(order_id__in=ids)
            .exclude(old="", new="")
            .update(old="", new="")
        )
        # the owner's reasons are business records and stay (plan-012 m8)
        notes = (
            CustomerReturn.objects.filter(order_id__in=ids)
            .exclude(customer_note="", staff_note="")
            .update(customer_note="", staff_note="")
        )
        carts = Cart.objects.filter(user_id=s.user_id).delete()[0]
        return {
            "return_notes": notes,
            "detail_changes": changes,
            "orders": len(orders),
            "gift_notes": lines,
            "carts": carts,
            "alert_names": _blank_alert_names([o.number for o in orders]),
        }


def _blank_alert_names(numbers: list[str]) -> int:
    """Staff-alert outbox rows quote the customer name next to the order number (R14)."""
    n = 0
    rows = NotificationOutbox.objects.filter(context__number__in=numbers, context__has_key="name")
    for row in rows:
        if not row.context.get("name"):
            continue
        row.context = {**row.context, "name": ""}
        row.save(update_fields=["context"])
        n += 1
    return n
