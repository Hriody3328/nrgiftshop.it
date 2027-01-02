"""Reads for orders. `build_context` loads everything `pricing.quote` needs. Nothing here
imports `OrderLineCost` or `OrderCost`: this module is what staff screens use (V24, T37); the
owner-only cost reads live in `owner_selectors`.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.files.storage import default_storage
from django.db.models import (
    Case,
    CharField,
    DecimalField,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone

from apps.catalogue.models import Variant
from apps.shop import selectors as shop_selectors
from apps.shop.models import CapKind
from apps.stock.selectors import thumb_subquery
from apps.stock.selectors.stock import available_for

from . import pin, pricing_providers, tokens
from .models import Order, OrderCredit, OrderEvent, OrderLine, OrderStatus, Payment
from .pricing import (
    CustomerRef,
    QuoteContext,
    QuoteItem,
    SettingsSnapshot,
    ShippingInfo,
    VariantInfo,
)

ZERO = Decimal("0.00")


def settings_snapshot() -> SettingsSnapshot:
    s = shop_selectors.get_settings()
    return SettingsSnapshot(
        free_shipping_threshold=s.free_shipping_threshold,
        deposit_pct=s.deposit_pct,
        deposit_min=s.deposit_min,
        deposit_full_below=s.deposit_full_below,
        pay_later_limit=s.pay_later_limit,
        option_a_enabled=s.option_a_enabled,
        option_b_enabled=s.option_b_enabled,
        option_c_enabled=s.option_c_enabled,
        max_line_qty=s.max_line_qty,
        max_order_units=s.max_order_units,
        express_caps=frozenset(shop_selectors.cap_list(CapKind.EXPRESS)),
        cod_caps=frozenset(shop_selectors.cap_list(CapKind.COD)),
        payments_updated_at=s.payments_updated_at,
        shipping_updated_at=s.shipping_updated_at,
    )


def variant_infos(variant_ids: Iterable[int]) -> dict[int, VariantInfo]:
    """Price, activity flags (variant, product, category) and free stock of each variant.
    Unknown ids are simply absent (the engine reports them as unbuyable)."""
    ids = {int(i) for i in variant_ids}
    free = available_for(ids)
    rows = Variant.objects.filter(pk__in=ids).select_related("product__category")
    return {
        v.pk: VariantInfo(
            variant_id=v.pk,
            price=v.price,
            compare_at_price=v.compare_at_price,
            variant_active=v.active,
            product_active=v.product.active,
            category_active=v.product.category.active,
            available=free.get(v.pk, 0),
            product_id=v.product_id,
            category_id=v.product.category_id,
        )
        for v in rows
    }


def build_context(
    items: Iterable[QuoteItem],
    *,
    delivery_method: str,
    cap: str,
    payment_option: str,
    level: str = "guest",
    now: datetime | None = None,
    coupon_code: str = "",
    customer: CustomerRef | None = None,
) -> QuoteContext:
    """Read settings, shipping methods, CAP lists, variants and availability for one quote. With
    a coupon code the registered code loaders run once; the always-loaders (offers) run once for
    any non-empty cart, with its variant ids. An empty cart with no code runs no loader."""
    now = now or timezone.now()
    code = (coupon_code or "").strip()
    items = tuple(items)  # read twice below (variants, facts): an iterator would be spent
    variant_ids = tuple(i.variant_id for i in items)
    return QuoteContext(
        variants=variant_infos(variant_ids),
        settings=settings_snapshot(),
        methods={
            m.code: ShippingInfo(m.code, m.fee, m.active, m.cutoff_time)
            for m in shop_selectors.shipping_methods()
        },
        delivery_method=delivery_method,
        cap=cap,
        payment_option=payment_option,
        now=now,
        level=level,
        coupon_code=code,
        customer=customer,
        facts=pricing_providers.load_facts(
            coupon_code=code, customer=customer, now=now, variant_ids=variant_ids
        ),
    )


# --- the ledger (D0004, F7) ----------------------------------------------------------------
@dataclass(frozen=True)
class Balance:
    """Everything is computed from the ledger rows; nothing is stored on the order."""

    total: Decimal
    credits: Decimal
    paid: Decimal  # payments + reinstatements - refunds - reversals (all methods, no credits)
    paypal_net: Decimal  # the same, PayPal rows only (the only money that confirms, V10)

    @property
    def amount_due(self) -> Decimal:
        return self.total - self.credits

    @property
    def balance(self) -> Decimal:
        return self.amount_due - self.paid

    @property
    def status(self) -> str:
        """unpaid / partial / paid / settled (nothing due, nothing paid) / overpaid."""
        if self.balance < 0:
            return "overpaid"
        if self.balance == 0:
            return "paid" if self.paid > 0 else "settled"
        return "partial" if self.paid > 0 else "unpaid"


SIGNED_AMOUNT = Case(
    When(kind__in=["payment", "reinstatement"], then=F("amount")),
    When(kind__in=["refund", "reversal"], then=-F("amount")),
    default=Value(ZERO),
    output_field=DecimalField(max_digits=12, decimal_places=2),
)
_SIGNED = SIGNED_AMOUNT  # old private name, kept for compatibility


def latest_flag_event_id(order: Order | int) -> int:
    """The id of the newest `review_flagged` event (0: none). One per flag, so it tells two flags
    of the same code apart (the clear-review guard)."""
    order_id = order if isinstance(order, int) else order.pk
    found = (
        OrderEvent.objects.filter(order_id=order_id, type="review_flagged")
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
    )
    return found or 0


def latest_tax_free_event(order_id: int, record_id: int) -> OrderEvent | None:
    """The newest Tax Free event (added, state, review) of one record (plan-023)."""
    return (
        OrderEvent.objects.filter(
            order_id=order_id,
            type__in=["tax_free_added", "tax_free_state", "tax_free_review"],
            data__record_id=record_id,
        )
        .order_by("-pk")
        .first()
    )


def tax_free_validated_at(order_id: int, record_id: int) -> datetime | None:
    """When the record was last moved to Validated, from the timeline; None if it never was."""
    return (
        OrderEvent.objects.filter(
            order_id=order_id,
            type="tax_free_state",
            data__record_id=record_id,
            data__state="validated",
        )
        .order_by("-pk")
        .values_list("at", flat=True)
        .first()
    )


def balance(order: Order) -> Balance:
    """One SQL aggregate over the Payment rows and one over the credits. Call it under the order
    lock when the answer decides a write."""
    sums = Payment.objects.filter(order_id=order.pk).aggregate(
        paid=Sum(_SIGNED), paypal=Sum(_SIGNED, filter=Q(method="paypal"))
    )
    credits = OrderCredit.objects.filter(order_id=order.pk).aggregate(s=Sum("amount"))["s"]
    return Balance(
        total=order.total,
        credits=credits or ZERO,
        paid=sums["paid"] or ZERO,
        paypal_net=sums["paypal"] or ZERO,
    )


_MONEY = DecimalField(max_digits=12, decimal_places=2)


def annotate_balance(qs: "QuerySet[Order]") -> "QuerySet[Order]":
    """Add `paid_sum`, `credit_sum` and `balance_due` to every order of `qs` in the same query
    (two correlated subqueries, no join, so no row duplication). Same sign rules as `balance()`:
    `paid_sum` = payments + reinstatements - refunds - reversals (all methods), `credit_sum` =
    credits, `balance_due` = total - credit_sum - paid_sum (negative = overpaid)."""
    paid = (
        Payment.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(s=Sum(SIGNED_AMOUNT))
        .values("s")
    )
    credit = (
        OrderCredit.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(s=Sum("amount"))
        .values("s")
    )
    return qs.annotate(
        paid_sum=Coalesce(Subquery(paid, output_field=_MONEY), Value(ZERO), output_field=_MONEY),
        credit_sum=Coalesce(
            Subquery(credit, output_field=_MONEY), Value(ZERO), output_field=_MONEY
        ),
    ).annotate(balance_due=F("total") - F("credit_sum") - F("paid_sum"))


def balances(orders: Iterable[Order]) -> dict[int, Balance]:
    """`balance()` for many orders in two queries (payments, credits). Keys are order ids; an
    order without rows gets zeros. Not locked: for display, never for a write decision."""
    by_id = {o.pk: o for o in orders}
    if not by_id:
        return {}
    paid: dict[int, Decimal] = {}
    paypal: dict[int, Decimal] = {}
    rows = (
        Payment.objects.filter(order_id__in=by_id)
        .order_by()
        .values("order_id")
        .annotate(paid=Sum(SIGNED_AMOUNT), paypal=Sum(SIGNED_AMOUNT, filter=Q(method="paypal")))
    )
    for r in rows:
        paid[r["order_id"]] = r["paid"] or ZERO
        paypal[r["order_id"]] = r["paypal"] or ZERO
    credits = {
        r["order_id"]: r["s"]
        for r in OrderCredit.objects.filter(order_id__in=by_id)
        .order_by()
        .values("order_id")
        .annotate(s=Sum("amount"))
    }
    return {
        pk: Balance(
            total=o.total,
            credits=credits.get(pk, ZERO),
            paid=paid.get(pk, ZERO),
            paypal_net=paypal.get(pk, ZERO),
        )
        for pk, o in by_id.items()
    }


# --- the one definition of an open cancel request (plan-008 R4) ----------------------------
CANCEL_OPEN_STATUSES = (OrderStatus.NEW, OrderStatus.CONFIRMED)


def open_cancel_request_q() -> Q:
    """Requested AND not closed AND still New or Confirmed. A request on an order that left those
    statuses (shipped, expired, ...) is not open even though its columns were never written."""
    return Q(
        cancel_requested_at__isnull=False,
        cancel_request_closed_at__isnull=True,
        status__in=CANCEL_OPEN_STATUSES,
    )


def bc_waiting_q() -> Q:
    """Option B / C orders that still wait for a manual confirm: New, or Cancelling that started
    from New (an abort would bring them back to New). Plan-022 R1-3."""
    return Q(payment_option__in=["B", "C"]) & (
        Q(status=OrderStatus.NEW)
        | Q(status=OrderStatus.CANCELLING, previous_status=OrderStatus.NEW)
    )


def cancel_request_is_open(order: Order) -> bool:
    """Python twin of `open_cancel_request_q()` for one loaded order."""
    return (
        order.cancel_requested_at is not None
        and order.cancel_request_closed_at is None
        and order.status in CANCEL_OPEN_STATUSES
    )


def ledger_summary(order: Order) -> dict[str, Any]:
    """What a customer or staff member may see of the money (no cost, no PayPal ids)."""
    b = balance(order)
    return {
        "total": b.total,
        "credits": b.credits,
        "amount_due": b.amount_due,
        "paid": b.paid,
        "balance": b.balance,
        "payment_status": b.status,
        "deposit_amount": order.deposit_amount,
    }


def open_unpaid_counts(
    *, ip_key: str = "", session_hash: str = "", user_id: int | None = None
) -> dict[str, int]:
    """Open (status new) orders per placement key, from the Order table (O5, V20)."""
    new = Order.objects.filter(status=OrderStatus.NEW)
    return {
        "ip": new.filter(placed_ip_key=ip_key).count() if ip_key else 0,
        "session": new.filter(placed_session_hash=session_hash).count() if session_hash else 0,
        # only orders placed while logged in (V20): a guest order linked later does not count
        "user": new.filter(user_id=user_id, placed_while_logged_in=True).count() if user_id else 0,
    }


# --- views for staff and customers (never cost, never PayPal ids) ---------------------------
ORDER_FIELDS = (
    "id", "number", "channel", "status", "previous_status", "needs_review", "review_reason",
    "user_id", "email", "name", "phone", "language", "addr_recipient", "addr_street", "addr_cap",
    "addr_city", "addr_province", "addr_phone", "addr_notes", "delivery_method", "payment_option",
    "subtotal", "savings", "coupon_code", "coupon_discount", "shipping_fee", "total",
    "deposit_amount", "expires_at", "created_at", "confirmed_at", "shipped_at", "ready_at",
    "delivered_at", "rejected_at", "expired_at", "cancelling_at", "cancelled_at", "refused_at",
    "pin_failures", "created_by_id",
)  # fmt: skip
LINE_FIELDS = (
    "id", "position", "variant_id", "product_name_it", "product_name_en", "variant_label_it",
    "variant_label_en", "sku", "qty", "list_price", "unit_price", "coupon_share", "gift_note",
    "gift_wrap",
)  # fmt: skip
PAYMENT_FIELDS = (
    "id", "kind", "method", "amount", "reference", "related_payment_id", "recorded_by_id",
    "note", "created_at",
)  # fmt: skip


# The only timeline events a customer may see (no review, PIN, ledger-correction or link events).
CUSTOMER_EVENTS = frozenset(
    {
        "placed",
        "auto_confirmed",
        "confirmed",
        "shipped",
        "ready_for_pickup",
        "delivered",
        "cancelled",
        "expired",
        "rejected",
        "delivery_refused",
        "deposit_received",
        "cancel_requested",
        "cancel_request_declined",
        "return_requested",
        "return_approved",
        "return_rejected",
        "return_received",
        "return_refunded",
        "return_closed",
        "partially_returned",
        "returned",
    }
)


@dataclass(frozen=True)
class OrderView:
    order: dict[str, Any]
    lines: list[dict[str, Any]]
    payments: list[dict[str, Any]]
    credits: list[dict[str, Any]]
    events: list[dict[str, Any]]
    ledger: dict[str, Any]


def staff_order_view(order_id: int) -> OrderView | None:
    """Plain dicts of explicit columns: the cost tables and their columns are not reachable."""
    row = Order.objects.filter(pk=order_id).values(*ORDER_FIELDS).first()
    if row is None:
        return None
    order = Order.objects.only("id", "total", "deposit_amount").get(pk=order_id)
    return OrderView(
        order=row,
        lines=list(OrderLine.objects.filter(order_id=order_id).values(*LINE_FIELDS)),
        payments=list(Payment.objects.filter(order_id=order_id).values(*PAYMENT_FIELDS)),
        credits=[
            dict(r)
            for r in OrderCredit.objects.filter(order_id=order_id).values(
                "id", "amount", "reason", "created_by_id", "created_at"
            )
        ],
        events=[
            dict(r)
            for r in OrderEvent.objects.filter(order_id=order_id).values(
                "id", "type", "from_status", "to_status", "user_id", "reason", "at", "data"
            )
        ],
        ledger=ledger_summary(order),
    )


def tracking_view(order: Order, *, pin_allowed: bool = True) -> dict[str, Any]:
    """What the tracking page shows the customer: timeline, lines, money, the pickup PIN.
    `pin_allowed` is False for a viewer who only reaches a linked guest order through the account
    link (L3): the PIN goes to the email link, not to whoever typed the email at checkout."""
    timeline = list(
        OrderEvent.objects.filter(order_id=order.pk, type__in=CUSTOMER_EVENTS)
        .order_by("at", "id")
        .values("type", "at")
    )
    lines = list(
        OrderLine.objects.filter(order_id=order.pk)
        .annotate(
            thumb=Coalesce(
                NullIf(F("variant__image__thumb"), Value("")),
                thumb_subquery("variant__product_id"),
                Value(""),
                output_field=CharField(),
            )
        )
        .values(
            "product_name_it", "product_name_en", "variant_label_it", "variant_label_en", "qty",
            "unit_price", "gift_wrap", "gift_note", "thumb",
        )
    )  # fmt: skip
    for line in lines:  # the photo of the product today; "" when it has none
        line["thumb"] = default_storage.url(line["thumb"]) if line["thumb"] else ""
    show_pin = (
        pin_allowed
        and order.delivery_method == "pickup"
        and order.status in (OrderStatus.NEW, OrderStatus.CONFIRMED, OrderStatus.READY_FOR_PICKUP)
        and order.pin_failures < settings.PICKUP_PIN_MAX_FAILURES
    )
    return {
        "number": order.number,
        "status": order.status,
        "delivery_method": order.delivery_method,
        "payment_option": order.payment_option,
        "subtotal": order.subtotal,
        "coupon_code": order.coupon_code,
        "coupon_discount": order.coupon_discount,
        "shipping_fee": order.shipping_fee,
        "timeline": timeline,
        "lines": lines,
        "ledger": ledger_summary(order),
        "pickup_pin": pin.pin_for(order.pk, order.pin_version) if show_pin else None,
    }


def can_view(request: Any, order: Order) -> bool:
    """The one access check: the account that owns the order, or a fresh session grant whose
    token prefix still matches (a rotation ends old grants). No grant, no access."""
    user = getattr(request, "user", None)
    if (
        user is not None
        and getattr(user, "is_authenticated", False)
        and order.user_id is not None
        and order.user_id == user.pk
    ):
        return True
    return has_session_grant(request, order)


def has_session_grant(request: Any, order: Order) -> bool:
    """True when the session holds a live token grant for this order (the email link)."""
    session = getattr(request, "session", None)
    if session is None:
        return False
    return tokens.has_grant(session, order.pk, order.access_token_hash, order.token_expires_at)


def may_see_pickup_pin(request: Any, order: Order) -> bool:
    """L3: the account that placed the order, or any viewer holding the email-link grant."""
    return order.placed_while_logged_in or has_session_grant(request, order)
