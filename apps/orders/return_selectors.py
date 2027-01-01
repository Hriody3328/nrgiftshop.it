"""Reads of returns (plan-012), for the portal and the storefront. No cost anywhere: owner cost
reads live in `owner_selectors`. Refund money (parts, totals, line values) is added only for the
owner; staff see the prices paid.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.core.paginator import Page, Paginator
from django.db.models import (
    CharField,
    Count,
    DecimalField,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce, NullIf, Replace
from django.utils import timezone

from apps.shop import selectors as shop_selectors
from apps.stock.selectors import thumb_subquery

from . import selectors as order_selectors
from .models import (
    RETURN_PAID_BACK,
    SHOP_FAULT,
    Channel,
    CustomerReturn,
    CustomerReturnLine,
    Order,
    OrderEvent,
    OrderLine,
    OrderStatus,
    ReturnOrigin,
    ReturnPartKind,
    ReturnPartStatus,
    ReturnReason,
    ReturnRefund,
    ReturnStatus,
    TaxFreeRecord,
    TaxFreeState,
)
from .rules import WITHDRAWAL_DAYS

ZERO = Decimal("0.00")
PER_PAGE = 25
_MONEY = DecimalField(max_digits=12, decimal_places=2)
# the units a return line stands for: what was received, or what was asked before that
_UNITS = Coalesce(F("qty_restock") + F("qty_damaged"), F("qty"), output_field=IntegerField())

S = ReturnStatus
STATUS_KEYS: dict[str, tuple[str, ...]] = {
    "open": (S.REQUESTED, S.APPROVED, S.RECEIVED, S.REFUNDING),
    "approve": (S.REQUESTED,),
    "receive": (S.APPROVED,),
    "refund": (S.RECEIVED, S.REFUNDING),
    "done": (S.REFUNDED, S.REJECTED, S.CLOSED),
    "all": tuple(S),
}


# --- the window and the units still returnable ---------------------------------------------------
def window_end(order: Order) -> date | None:
    """The last day (shop time) a return can be asked; None before delivery."""
    if order.delivered_at is None:
        return None
    days = shop_selectors.get_settings().return_window_days
    return timezone.localdate(order.delivered_at) + timedelta(days=days)


def is_outside_window(order: Order, *, now: datetime | None = None) -> bool:
    end = window_end(order)
    return end is None or timezone.localdate(now or timezone.now()) > end


def _thumb(variant: str) -> Coalesce:
    """The stored thumb of a line's product: the variant's own photo, else the product's first."""
    return Coalesce(
        NullIf(F(f"{variant}__image__thumb"), Value("")),
        thumb_subquery(f"{variant}__product_id"),
        Value(""),
        output_field=CharField(),
    )


def _lines_with_left(order: Order) -> "QuerySet[OrderLine]":
    taken = (
        CustomerReturnLine.objects.filter(order_line_id=OuterRef("pk"))
        .exclude(customer_return__status=S.REJECTED)
        .order_by()
        .values("order_line_id")
        .annotate(n=Sum(_UNITS))
        .values("n")
    )
    return (
        OrderLine.objects.filter(order_id=order.pk)
        .annotate(taken=Coalesce(Subquery(taken, output_field=IntegerField()), Value(0)))
        .order_by("id")
    )


def units_left(order: Order) -> dict[int, int]:
    """{order line id: units that can still go into a return}. One query."""
    rows = _lines_with_left(order).values_list("pk", "qty", "taken")  # type: ignore[misc]
    return {pk: max(qty - taken, 0) for pk, qty, taken in rows}


@dataclass(frozen=True)
class ReturnableLine:
    order_line_id: int
    variant_id: int
    name: str
    label: str
    sku: str
    unit_price: Decimal  # the price paid per unit, before the coupon share
    qty: int
    left: int
    returnable: bool  # the product's flag (the owner may still take it, with a reason)
    thumb: str = ""  # stored path


def returnable_lines(
    order: Order, *, now: datetime | None = None, language: str = "en"
) -> list[ReturnableLine]:
    """Every line of the order, also those with nothing left. `now` is unused for the lines; ask
    `is_outside_window(order, now=now)` for the window. `language` picks the names (the portal is
    English, the customer's page is not)."""
    en = language.startswith("en")
    rows = (
        _lines_with_left(order)
        .select_related("variant__product")
        .annotate(thumb_path=_thumb("variant"))
    )
    return [
        ReturnableLine(
            order_line_id=ln.pk,
            variant_id=ln.variant_id,
            name=(ln.product_name_en if en else "") or ln.product_name_it,
            label=(ln.variant_label_en if en else "") or ln.variant_label_it,
            sku=ln.sku,
            unit_price=ln.unit_price,
            qty=ln.qty,
            left=max(ln.qty - ln.taken, 0),  # type: ignore[attr-defined]
            returnable=ln.variant.product.returnable,
            thumb=ln.thumb_path or "",
        )
        for ln in rows
    ]


@dataclass(frozen=True)
class ReturnableOrder:
    number: str
    name: str  # "" for a counter sale without a name
    channel: str
    delivered_at: datetime
    total: Decimal
    pcs_left: int
    products: list[str]
    thumb: str
    outside: bool


FIND_LIMIT = 8


def find_returnable(q: str = "", limit: int = FIND_LIMIT) -> list[ReturnableOrder]:
    """The orders New return offers: delivered, with units left, the latest delivery first. An
    empty `q` gives the ones still inside the window; `q` searches number, name, email, phone,
    product and SKU, also outside it (the page says so). Three queries at most."""
    ordered = (
        OrderLine.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(n=Sum("qty"))
        .values("n")
    )
    taken = (
        CustomerReturnLine.objects.filter(customer_return__order_id=OuterRef("pk"))
        .exclude(customer_return__status=S.REJECTED)
        .order_by()
        .values("customer_return__order_id")
        .annotate(n=Sum(_UNITS))
        .values("n")
    )
    qs = Order.objects.filter(
        status__in=(OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED),
        delivered_at__isnull=False,
    ).annotate(
        pcs_left=Coalesce(Subquery(ordered, output_field=IntegerField()), Value(0))
        - Coalesce(Subquery(taken, output_field=IntegerField()), Value(0))
    )
    qs = qs.filter(pcs_left__gt=0)
    days = shop_selectors.get_settings().return_window_days
    first_day = timezone.localdate() - timedelta(days=days)
    text = (q or "").strip()
    if text:
        lines = OrderLine.objects.filter(order_id=OuterRef("pk")).filter(
            Q(sku__icontains=text)
            | Q(product_name_en__icontains=text)
            | Q(product_name_it__icontains=text)
        )
        compact = text.replace(" ", "")
        qs = qs.annotate(_phone_compact=Replace("phone", Value(" "), Value(""))).filter(
            Q(number__icontains=text)
            | Q(name__icontains=text)
            | Q(email__icontains=text)
            | Q(_phone_compact__icontains=compact)
            | Exists(lines)
        )
    else:
        qs = qs.filter(delivered_at__date__gte=first_day)
    orders = list(qs.order_by("-delivered_at", "-id")[:limit])
    names: dict[int, list[str]] = {}
    thumbs: dict[int, str] = {}
    rows = (
        OrderLine.objects.filter(order_id__in=[o.pk for o in orders])
        .annotate(thumb_path=_thumb("variant"))
        .order_by("order_id", "id")
        .values_list("order_id", "product_name_en", "product_name_it", "thumb_path")
    )
    for order_id, name_en, name_it, thumb in rows:
        names.setdefault(order_id, []).append(name_en or name_it)
        if thumb:
            thumbs.setdefault(order_id, thumb)
    return [
        ReturnableOrder(
            number=o.number,
            name=o.name,
            channel=o.channel,
            delivered_at=o.delivered_at,  # type: ignore[arg-type]
            total=o.total,
            pcs_left=o.pcs_left,
            products=names.get(o.pk, []),
            thumb=thumbs.get(o.pk, ""),
            outside=timezone.localdate(o.delivered_at) < first_day,
        )
        for o in orders
    ]


def can_start_return(order: Order) -> bool:
    """A delivered or partially returned order with units left. The window is not looked at: the
    owner may go outside it."""
    if order.status not in (OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED):
        return False
    return any(units_left(order).values())


def has_open_request(order: Order) -> bool:
    """A return the customer asked for that the shop has not received or refused yet."""
    return CustomerReturn.objects.filter(
        order_id=order.pk, origin=ReturnOrigin.CUSTOMER, status__in=(S.REQUESTED, S.APPROVED)
    ).exists()


def can_request_return(order: Order, *, now: datetime | None = None) -> bool:
    """Whether the customer may ask for a return from their account: a delivered online order,
    inside the window, no request open, and a returnable unit left. The service checks it again."""
    if (
        order.channel != Channel.ONLINE
        or order.status not in (OrderStatus.DELIVERED, OrderStatus.PARTIALLY_RETURNED)
        or is_outside_window(order, now=now)
        or has_open_request(order)
    ):
        return False
    return any(ln.left and ln.returnable for ln in returnable_lines(order))


def has_live_tax_free(order_id: int) -> bool:
    return (
        TaxFreeRecord.objects.filter(order_id=order_id)
        .exclude(state=TaxFreeState.CANCELLED)
        .exists()
    )


# --- lists ---------------------------------------------------------------------------------------
def _pcs() -> Coalesce:
    units = (
        CustomerReturnLine.objects.filter(customer_return_id=OuterRef("pk"))
        .order_by()
        .values("customer_return_id")
        .annotate(n=Sum(_UNITS))
        .values("n")
    )
    return Coalesce(Subquery(units, output_field=IntegerField()), Value(0))


def _part_money(total: Sum, **filters: Any) -> Subquery:
    """A sum over a return's money parts (not the written-off credit)."""
    parts = (
        ReturnRefund.objects.filter(customer_return_id=OuterRef("pk"), **filters)
        .exclude(kind=ReturnPartKind.CREDIT)
        .order_by()
        .values("customer_return_id")
        .annotate(s=total)
        .values("s")
    )
    return Subquery(parts, output_field=_MONEY)


def _search(q: str, channel: str = "") -> "QuerySet[CustomerReturn]":
    """Returns whose own number, order number or customer (name, email, phone) holds `q`, of one
    order channel ("" = all)."""
    qs = CustomerReturn.objects.all()
    if channel:
        qs = qs.filter(order__channel=channel)
    text = (q or "").strip()
    if text:
        compact = text.replace(" ", "")
        qs = qs.annotate(_phone_compact=Replace("order__phone", Value(" "), Value(""))).filter(
            Q(number__icontains=text)
            | Q(order__number__icontains=text)
            | Q(order__name__icontains=text)
            | Q(order__email__icontains=text)
            | Q(_phone_compact__icontains=compact)
        )
    return qs


def status_counts(q: str = "", channel: str = "") -> dict[str, int]:
    """{status key: returns in it} for the cards above the list, with the list's search and
    channel. One aggregate query."""
    counts = _search(q, channel).aggregate(
        **{key: Count("id", filter=Q(status__in=statuses)) for key, statuses in STATUS_KEYS.items()}
    )
    return {key: counts[key] or 0 for key in STATUS_KEYS}


def return_list(
    status_key: str = "open",
    q: str = "",
    page: Any = 1,
    *,
    owner: bool = False,
    channel: str = "",
) -> Page:
    """The portal list, newest first: one page query plus the pager's count. Rows are dicts:
    id, number, status, reason, origin, created_at, order_number, channel, customer, pcs, and
    `refund_total`, `planned` (the money parts) and `paid_back` (what really went back) for the
    owner only. Unknown `status_key` means "open"; `q` searches the numbers and the customer."""
    statuses = STATUS_KEYS.get(status_key, STATUS_KEYS["open"])
    qs = _search(q, channel).filter(status__in=statuses)
    fields = ["id", "number", "status", "reason", "origin", "created_at", "pcs"]
    if owner:
        qs = qs.annotate(
            planned=_part_money(Sum("amount")),
            paid_back=_part_money(Sum(RETURN_PAID_BACK), status=ReturnPartStatus.COMPLETED),
        )
        fields += ["refund_total", "planned", "paid_back"]
    rows = (
        qs.annotate(
            pcs=_pcs(),
            order_number=F("order__number"),
            channel=F("order__channel"),
            # as the orders list names them: typed name, account name, account or order email
            customer=Coalesce(
                NullIf("order__name", Value("")),
                NullIf("order__user__full_name", Value("")),
                NullIf("order__user__email", Value("")),
                F("order__email"),
                Value(""),
                output_field=CharField(),
            ),
        )
        .values(*fields, "order_number", "channel", "customer")
        .order_by("-created_at", "-id")
    )
    return Paginator(rows, PER_PAGE).get_page(page)


@dataclass(frozen=True)
class ReturnSummary:
    id: int
    number: str
    status: str
    reason: str
    created_at: datetime
    pcs: int


def order_returns(order_id: int) -> list[ReturnSummary]:
    """The Returns card of an order page (no money). One query."""
    rows = (
        CustomerReturn.objects.filter(order_id=order_id)
        .annotate(pcs=_pcs())
        .order_by("id")
        .values("id", "number", "status", "reason", "created_at", "pcs")
    )
    return [ReturnSummary(**r) for r in rows]


@dataclass(frozen=True)
class CustomerReturnView:
    id: int
    number: str
    status: str
    created_at: datetime
    pcs: int
    refunded: Decimal  # money given back (completed PayPal and shop parts, no credit)
    rejected_reason: str  # only for a rejected return


def customer_returns(order_id: int) -> list[CustomerReturnView]:
    """What the customer's order page shows. One query. The caller checks the order is theirs."""
    money = (
        ReturnRefund.objects.filter(
            customer_return_id=OuterRef("pk"), status=ReturnPartStatus.COMPLETED
        )
        .exclude(kind=ReturnPartKind.CREDIT)
        .order_by()
        .values("customer_return_id")
        .annotate(s=Sum(RETURN_PAID_BACK))  # what PayPal really paid back, not the plan
        .values("s")
    )
    rows = (
        CustomerReturn.objects.filter(order_id=order_id)
        .annotate(
            pcs=_pcs(),
            refunded=Coalesce(
                Subquery(money, output_field=_MONEY), Value(ZERO), output_field=_MONEY
            ),
        )
        .order_by("id")
        .values("id", "number", "status", "created_at", "pcs", "refunded", "decision_reason")
    )
    return [
        CustomerReturnView(
            id=r["id"],
            number=r["number"],
            status=r["status"],
            created_at=r["created_at"],
            pcs=r["pcs"],
            refunded=r["refunded"],
            rejected_reason=r["decision_reason"] if r["status"] == S.REJECTED else "",
        )
        for r in rows
    ]


# --- one return ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class ReturnLineView:
    id: int
    order_line_id: int
    name: str
    label: str
    sku: str
    unit_price: Decimal
    ordered: int
    qty: int
    qty_restock: int | None
    qty_damaged: int | None
    value: Decimal | None  # owner only
    thumb: str = ""  # stored path


@dataclass(frozen=True)
class ReturnPartView:
    id: int
    kind: str
    status: str
    amount: Decimal
    method: str  # the source payment's method; "" for the credit part
    reference: str
    drop_reason: str
    paid_back: Decimal | None  # what really went back; None until completed and for the credit


def _paid_back(part: ReturnRefund) -> Decimal | None:
    """The amount of the refund row when one is linked (PayPal may give back another amount)."""
    if part.status != ReturnPartStatus.COMPLETED or part.kind == ReturnPartKind.CREDIT:
        return None
    return part.refund_payment.amount if part.refund_payment else part.amount


@dataclass(frozen=True)
class ReturnPage:
    row: CustomerReturn  # `order` is loaded; money fields are for the owner templates only
    lines: list[ReturnLineView]
    pcs: int
    timeline: list[Any]  # dicts: type, at, user__full_name
    parts: list[ReturnPartView] | None  # None for staff
    goods_value: Decimal | None  # None for staff
    refund_total: Decimal | None  # None for staff
    shipping_refund: Decimal | None  # None for staff
    adjust_reason: str  # "" for staff


def return_page(number: str, *, owner: bool) -> ReturnPage | None:
    """The detail page: 3 queries for staff, 4 for the owner. None for an unknown number."""
    ret = CustomerReturn.objects.select_related("order").filter(number=number).first()
    if ret is None:
        return None
    lines = [
        ReturnLineView(
            id=ln.pk,
            order_line_id=ln.order_line_id,
            name=ln.order_line.product_name_en or ln.order_line.product_name_it,
            label=ln.order_line.variant_label_en or ln.order_line.variant_label_it,
            sku=ln.order_line.sku,
            unit_price=ln.order_line.unit_price,
            ordered=ln.order_line.qty,
            qty=ln.qty,
            qty_restock=ln.qty_restock,
            qty_damaged=ln.qty_damaged,
            value=ln.value if owner else None,
            thumb=ln.thumb_path or "",
        )
        for ln in CustomerReturnLine.objects.filter(customer_return_id=ret.pk)
        .select_related("order_line")
        .annotate(thumb_path=_thumb("order_line__variant"))
        .order_by("position", "id")
    ]
    timeline = list(
        OrderEvent.objects.filter(order_id=ret.order_id, data__return_id=ret.pk)
        .order_by("at", "id")
        .values("type", "at", "user__full_name")
    )
    parts = None
    if owner:
        parts = [
            ReturnPartView(
                id=p.pk,
                kind=p.kind,
                status=p.status,
                amount=p.amount,
                method=p.source_payment.method if p.source_payment else "",
                reference=(p.source_payment.reference or p.source_payment.paypal_capture_id or "")
                if p.source_payment
                else "",
                drop_reason=p.drop_reason,
                paid_back=_paid_back(p),
            )
            for p in ReturnRefund.objects.filter(customer_return_id=ret.pk)
            .select_related("source_payment", "refund_payment")
            .order_by("id")
        ]
    return ReturnPage(
        row=ret,
        lines=lines,
        pcs=sum(
            ln.qty if ln.qty_restock is None else ln.qty_restock + (ln.qty_damaged or 0)
            for ln in lines
        ),
        timeline=timeline,
        parts=parts,
        goods_value=ret.goods_value if owner else None,
        refund_total=ret.refund_total if owner else None,
        shipping_refund=ret.shipping_refund if owner else None,
        adjust_reason=ret.adjust_reason if owner else "",
    )


@dataclass(frozen=True)
class RefundSuggestion:
    goods_value: Decimal
    shipping_allowed: bool
    shipping_fee: Decimal  # 0 when not allowed
    total: Decimal  # goods + shipping, never above `max_total`
    max_total: Decimal  # what the order still counts as due (paid plus unpaid)
    credit_only: Decimal  # the part of `total` that was never paid: written off, no money
    paid: Decimal
    balance: Decimal  # > 0 unpaid, < 0 overpaid (the refund service refuses that)


def _delivery_fee_due(order: Order, ret: CustomerReturn) -> Decimal:
    """The delivery fee a full return gives back. A shop fault: what was paid. A change of mind
    within the legal withdrawal time (every such return of the order): what was paid, but never
    more than standard delivery costs (Consumer Code art. 56: no extra for a faster method)."""
    if ret.reason in SHOP_FAULT:
        return order.shipping_fee
    if ret.reason != ReturnReason.CHANGED_MIND or order.delivered_at is None:
        return ZERO
    last_day = timezone.localdate(order.delivered_at) + timedelta(days=WITHDRAWAL_DAYS)
    others = (
        CustomerReturn.objects.filter(order_id=order.pk)
        .exclude(pk=ret.pk)
        .exclude(status=S.REJECTED)
        .exclude(reason__in=SHOP_FAULT)
        .values_list("reason", "created_at")
    )
    for reason, asked in [(ret.reason, ret.created_at), *others]:
        if reason != ReturnReason.CHANGED_MIND or timezone.localdate(asked) > last_day:
            return ZERO
    if order.delivery_method == "standard":
        return order.shipping_fee
    standard = next(
        (m.fee for m in shop_selectors.shipping_methods() if m.code == "standard"), ZERO
    )
    return min(order.shipping_fee, standard)


def refund_suggestion(ret: CustomerReturn) -> RefundSuggestion:
    """Owner only: what to propose for a received return. Shipping is allowed only when this
    receive completes the whole order, and by the rule of `_delivery_fee_due`."""
    order = ret.order
    b = order_selectors.balance(order)
    goods = ret.goods_value or ZERO
    shipping = ZERO
    shipping_repaid = (
        CustomerReturn.objects.filter(order_id=order.pk, shipping_refund__gt=0)
        .exclude(pk=ret.pk)
        .exists()
    )
    fee = _delivery_fee_due(order, ret)
    if fee > 0 and not shipping_repaid:
        received = (
            CustomerReturnLine.objects.filter(order_line__order_id=order.pk)
            .exclude(customer_return__status=S.REJECTED)
            .aggregate(n=Sum(F("qty_restock") + F("qty_damaged")))["n"]
        )
        ordered = OrderLine.objects.filter(order_id=order.pk).aggregate(n=Sum("qty"))["n"]
        if received == ordered:
            shipping = fee
    max_total = max(b.amount_due, ZERO)
    total = min(goods + shipping, max_total)
    return RefundSuggestion(
        goods_value=goods,
        shipping_allowed=shipping > 0,
        shipping_fee=shipping,
        total=total,
        max_total=max_total,
        credit_only=max(min(total, b.balance), ZERO),
        paid=b.paid,
        balance=b.balance,
    )
