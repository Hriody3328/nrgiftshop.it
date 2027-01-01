"""Customer-side reads (plan-007): My orders, the owner extras of the order page, the receipt.

Every function takes the account id and filters by it (S06: a foreign order is a missing one).
Nothing here returns cost, profit, `Payment.reference` / `note` or a PayPal id.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.core.files.storage import default_storage
from django.db.models import DecimalField, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.translation import get_language

from apps.catalogue.models import ProductImage
from apps.shop import selectors as shop_selectors

from . import return_selectors
from .models import Channel, Order, OrderCredit, OrderLine, OrderStatus, Payment
from .return_selectors import CustomerReturnView
from .selectors import SIGNED_AMOUNT, balance

PAGE_SIZE = 10
THUMBS = 3
ZERO = Decimal("0.00")
CANCELLABLE = (OrderStatus.NEW, OrderStatus.CONFIRMED)
# only these ledger rows are the customer's business (a reversal or reinstatement is internal)
VISIBLE_KINDS = ("payment", "refund")
# closed without a sale, or already delivered (which needs a zero balance: a later gap is money
# PayPal took back, the shop's matter): nothing more is asked of the customer
NO_DUE = (
    OrderStatus.CANCELLING,
    OrderStatus.CANCELLED,
    OrderStatus.EXPIRED,
    OrderStatus.REJECTED,
    OrderStatus.DELIVERY_REFUSED,
    OrderStatus.DELIVERED,
    OrderStatus.PARTIALLY_RETURNED,
    OrderStatus.RETURNED,
)


@dataclass(frozen=True)
class OrderRow:
    number: str
    created_at: datetime
    status: str
    total: Decimal
    items: int
    thumbs: tuple[str, ...]
    paid: Decimal
    payment_badge: str  # "unpaid" | "deposit" | "paid" (no full balance maths, BRD 07 section 4)
    due: Decimal  # still to pay, never below 0; 0 once the order is closed


@dataclass(frozen=True)
class OrdersPage:
    rows: list[OrderRow]
    page: int
    num_pages: int
    total: int

    @property
    def has_next(self) -> bool:
        return self.page < self.num_pages

    @property
    def has_previous(self) -> bool:
        return self.page > 1

    @property
    def out_of_range(self) -> bool:
        """True for a page past the end (the view answers 404; page 1 is never out of range)."""
        return self.page < 1 or (self.page > 1 and self.page > self.num_pages)


def _badge(paid: Decimal, due: Decimal) -> str:
    """`due` is the total less the credits (a credited order is paid when the rest is paid)."""
    if paid <= 0:
        return "unpaid"
    return "paid" if paid >= due else "deposit"


def _thumbs(order_ids: list[int]) -> dict[int, list[str]]:
    """Up to three thumbnail URLs per order, in line order: 2 queries for the whole page."""
    lines = (
        OrderLine.objects.filter(order_id__in=order_ids)
        .order_by("order_id", "position", "id")
        .values_list("order_id", "variant__image__thumb", "variant__product_id")
    )
    picked: dict[int, list[tuple[str, int]]] = {}
    for order_id, thumb, product_id in lines:
        bucket = picked.setdefault(order_id, [])
        if len(bucket) < THUMBS:
            bucket.append((thumb or "", product_id))
    need = {pid for bucket in picked.values() for thumb, pid in bucket if not thumb}
    first: dict[int, str] = {}
    for product_id, thumb in (
        ProductImage.objects.filter(product_id__in=need)
        .order_by("product_id", "sort", "id")
        .values_list("product_id", "thumb")
    ):
        first.setdefault(product_id, thumb)
    return {
        oid: [
            default_storage.url(t)
            for t in (thumb or first.get(pid, "") for thumb, pid in bucket)
            if t
        ]
        for oid, bucket in picked.items()
    }


def customer_orders(user_id: int, page: int = 1) -> OrdersPage:
    """The account's orders, newest first, 10 per page. Four queries however many rows.
    A counter sale that was never delivered (plan-024) is not listed."""
    mine = Order.objects.filter(user_id=user_id).exclude(
        channel=Channel.STORE, delivered_at__isnull=True
    )
    total = mine.count()
    num_pages = max(1, -(-total // PAGE_SIZE))
    if page < 1 or page > num_pages:
        return OrdersPage([], page, num_pages, total)
    paid_sq = (
        Payment.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(s=Sum(SIGNED_AMOUNT))
        .values("s")
    )
    credit_sq = (
        OrderCredit.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(s=Sum("amount"))
        .values("s")
    )
    items_sq = (
        OrderLine.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(s=Sum("qty"))
        .values("s")
    )
    start = (page - 1) * PAGE_SIZE
    orders = list(
        mine.annotate(
            paid_sum=Coalesce(
                Subquery(paid_sq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                Value(ZERO),
            ),
            credit_sum=Coalesce(
                Subquery(credit_sq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                Value(ZERO),
            ),
            item_count=Coalesce(Subquery(items_sq, output_field=IntegerField()), Value(0)),
        )
        .order_by("-created_at", "-id")
        .only("id", "number", "created_at", "status", "total")[start : start + PAGE_SIZE]
    )
    thumbs = _thumbs([o.pk for o in orders])
    rows = [
        OrderRow(
            number=o.number,
            created_at=o.created_at,
            status=o.status,
            total=o.total,
            items=o.item_count,
            thumbs=tuple(thumbs.get(o.pk, [])),
            paid=o.paid_sum,
            payment_badge=_badge(o.paid_sum, o.total - o.credit_sum),
            due=ZERO if o.status in NO_DUE else max(o.total - o.credit_sum - o.paid_sum, ZERO),
        )
        for o in orders
    ]
    return OrdersPage(rows, page, num_pages, total)


@dataclass(frozen=True)
class OwnerExtras:
    address: dict[str, str]
    contact: dict[str, str]
    payments: list[dict[str, Any]]
    credit_total: Decimal
    can_request_cancel: bool
    cancel_requested_at: datetime | None
    cancel_request_outcome: str  # "" (open or none) / "approved" / "declined"
    returns: list[CustomerReturnView]
    can_request_return: bool
    return_until: date | None  # the last day a return can be asked, None before delivery


def _visible_payments(order_id: int) -> list[dict[str, Any]]:
    rows = (
        Payment.objects.filter(order_id=order_id, kind__in=VISIBLE_KINDS)
        .order_by("created_at", "id")
        .values("kind", "method", "amount", "created_at")
    )
    return [dict(r) for r in rows]


def owner_extras(order: Order, user_id: int) -> OwnerExtras | None:
    """What only the owning account sees on the order page; None for anyone else."""
    if order.user_id is None or order.user_id != user_id:
        return None
    credits = OrderCredit.objects.filter(order_id=order.pk).aggregate(s=Sum("amount"))["s"]
    pickup = order.delivery_method == "pickup"
    delivered = order.delivered_at is not None  # nothing to read about returns before that
    return OwnerExtras(
        address={}
        if pickup
        else {
            "recipient": order.addr_recipient,
            "street": order.addr_street,
            "cap": order.addr_cap,
            "city": order.addr_city,
            "province": order.addr_province,
            "phone": order.addr_phone,
            "notes": order.addr_notes,
        },
        contact={"name": order.name, "phone": order.phone, "email": order.email or ""},
        payments=_visible_payments(order.pk),
        credit_total=credits or ZERO,
        can_request_cancel=(
            order.channel == "online"
            and order.status in CANCELLABLE
            and order.cancel_requested_at is None
        ),
        cancel_requested_at=order.cancel_requested_at,
        cancel_request_outcome=order.cancel_request_outcome,
        returns=return_selectors.customer_returns(order.pk) if delivered else [],
        can_request_return=delivered and return_selectors.can_request_return(order),
        return_until=return_selectors.window_end(order) if delivered else None,
    )


def receipt_view(order: Order) -> dict[str, Any]:
    """Everything the printable receipt shows (no cost, no PayPal ids, no gift notes)."""
    en = (get_language() or "it").startswith("en")
    s = shop_selectors.get_settings()
    lines = []
    for ln in OrderLine.objects.filter(order_id=order.pk).order_by("position", "id"):
        name = (ln.product_name_en if en else "") or ln.product_name_it
        label = (ln.variant_label_en if en else "") or ln.variant_label_it
        lines.append(
            {
                "name": name,
                "variant": label,
                "qty": ln.qty,
                "unit_price": ln.unit_price,
                "line_total": ln.unit_price * ln.qty,
                "gift_wrap": ln.gift_wrap,
            }
        )
    b = balance(order)
    return {
        "shop": {
            "name": s.shop_name,
            "legal_name": s.legal_name,
            "vat_number": s.vat_number,
            "street": s.address_street,
            "cap": s.address_cap,
            "city": s.address_city,
            "province": s.address_province,
            "phone": s.phone,
            "email": s.email,
        },
        "number": order.number,
        "created_at": order.created_at,
        "status": order.status,
        "name": order.name,
        "lines": lines,
        "subtotal": order.subtotal,
        "coupon_code": order.coupon_code,
        "coupon_discount": order.coupon_discount,
        "shipping_fee": order.shipping_fee,
        "total": order.total,
        "credits": b.credits,
        "payments": _visible_payments(order.pk),
        "paid": b.paid,
        "balance": b.balance,
    }
