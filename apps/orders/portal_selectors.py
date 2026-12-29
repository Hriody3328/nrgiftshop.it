"""Portal read models for the order screens (plan-008 section 2.4, F01, F02, F03, F11, F12).

Staff-safe: nothing here imports `OrderCost` / `OrderLineCost` (T37, S02). The owner's cost and
profit figures live in `owner_selectors`.

Definitions used by the Home cards and the list filters (one place, so a card and the list it
opens always agree). "Now" is passed in or read once; "today" is a `Europe/Rome` calendar day.

* **to_confirm**: status New, online, not expired, and either option B whose verified PayPal net
  covers the deposit, or option C (pay later) whose `expires_at` is in the future. Option A is
  excluded (the PayPal payment confirms it). The `needs_review` flag does not hide an order here:
  it is still waiting for a person (the detail page explains why Confirm is missing).
* **waiting_payment**: status New, online, option A or B, not expired, and not yet in `to_confirm`
  (an A order, or a B order whose deposit has not arrived).
* **ready_pickup**: status Ready for pickup.
* **due**: status Confirmed / Shipped / Ready with a balance above zero (cash to collect).
* **needs_review**: `needs_review` is set (any status).
* **cancel_requested**: `selectors.open_cancel_request_q()` (requested, not closed, and the
  status is still New or Confirmed).
* **bc_new**: `selectors.bc_waiting_q()` (B / C orders New, or cancelling from New): the orders
  that block turning Manual confirm off.
* **to_prepare** (Home only): status Confirmed.
* **deliveries**: delivery method express, status Confirmed or Shipped.
* **sales**: orders with `delivered_at` inside the day and status Delivered / Partially returned;
  the amount is the sum of `total`.

Tabs: `new` = New; `confirmed` = Confirmed; `shipped` = Shipped and Ready for pickup (everything
that has left the shelf and is not delivered); `all` = every order.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import (
    Case,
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
    When,
)
from django.db.models.functions import Coalesce, NullIf, Replace
from django.utils import timezone

from apps.accounts.models import CustomerProfile, Role, User
from apps.catalogue.models import Variant
from apps.shop import selectors as shop_selectors
from apps.stock.selectors import alerts, rates, thumb_subquery
from apps.stock.selectors.stock import available_for

from . import actions, hooks, rules
from .models import (
    Channel,
    Order,
    OrderCredit,
    OrderEvent,
    OrderLine,
    OrderStatus,
    Payment,
    TaxFreeRecord,
)
from .selectors import (
    SIGNED_AMOUNT,
    Balance,
    OrderView,
    annotate_balance,
    bc_waiting_q,
    cancel_request_is_open,
    open_cancel_request_q,
    settings_snapshot,
    staff_order_view,
)

S = OrderStatus
ZERO = Decimal("0.00")
_MONEY = DecimalField(max_digits=12, decimal_places=2)

TABS = ("new", "confirmed", "shipped", "all")
FILTERS = (
    "to_confirm",
    "waiting_payment",
    "ready_pickup",
    "due",
    "needs_review",
    "cancel_requested",
    "bc_new",
)
METHODS = ("standard", "express", "pickup")
CHANNELS = ("online", "store")
PAY_METHODS = ("cash", "card_terminal", "bank_transfer", "paypal")  # the counter's filter (`pm`)
_COLLECTABLE = (S.CONFIRMED, S.SHIPPED, S.READY_FOR_PICKUP)
_SOLD = (S.DELIVERED, S.PARTIALLY_RETURNED)
RATE_JUMP_DAYS = 7


# --- shared query pieces -----------------------------------------------------------------------
def _with_paypal_net(qs: "QuerySet[Order]") -> "QuerySet[Order]":
    """Add `paypal_net`: Σ signed PayPal rows (same sign rules as `Balance.paypal_net`)."""
    net = (
        Payment.objects.filter(order_id=OuterRef("pk"), method="paypal")
        .order_by()
        .values("order_id")
        .annotate(s=Sum(SIGNED_AMOUNT))
        .values("s")
    )
    return qs.annotate(
        paypal_net=Coalesce(Subquery(net, output_field=_MONEY), Value(ZERO), output_field=_MONEY)
    )


def annotate_list_extras(qs: "QuerySet[Order]") -> "QuerySet[Order]":
    """What an order row needs besides the balance: the linked user (for the customer label) and
    `pay_method`, the method of the order's first payment row (the counter's Cash / Card label),
    and `tax_free_state`, the state of the live Tax Free record (None: no record; plan-023).
    Shared by the orders list, Home's latest orders and the customer page, so none of them
    queries per row."""
    first_method = (
        Payment.objects.filter(order_id=OuterRef("pk"), kind="payment")
        .order_by("id")
        .values("method")[:1]
    )
    tax_free = (
        TaxFreeRecord.objects.filter(order_id=OuterRef("pk"))
        .exclude(state="cancelled")
        .order_by("-id")
        .values("state")[:1]
    )
    return qs.select_related("user").annotate(
        pay_method=Subquery(first_method, output_field=CharField()),
        tax_free_state=Subquery(tax_free, output_field=CharField()),
    )


def _to_confirm_q(now: datetime) -> Q:
    new = Q(status=S.NEW, channel=Channel.ONLINE)
    deposit_in = Q(payment_option="B", deposit_amount__gt=0, paypal_net__gte=F("deposit_amount"))
    pay_later = Q(payment_option="C", expires_at__gt=now)
    return new & (deposit_in | pay_later)


def _waiting_payment_q(now: datetime) -> Q:
    live = Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    new = Q(status=S.NEW, channel=Channel.ONLINE, payment_option__in=["A", "B"]) & live
    return new & ~Q(payment_option="B", deposit_amount__gt=0, paypal_net__gte=F("deposit_amount"))


def _due_q() -> Q:
    return Q(status__in=_COLLECTABLE, balance_due__gt=0)


def _day_window(day: date) -> tuple[datetime, datetime]:
    """[start, end) of a local calendar day as aware datetimes (DST-safe: two `make_aware`)."""
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), tz)
    end = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min), tz)
    return start, end


# --- the orders list (F02) ----------------------------------------------------------------------
def new_online_count(since: datetime) -> int:
    """How many orders the Online tab ("All") lists that were created after `since`. One COUNT:
    it starts from `order_list` so the badge and the list agree (unused columns are dropped)."""
    return order_list(channel=Channel.ONLINE).filter(created_at__gt=since).count()


def order_list(
    *,
    tab: str = "all",
    filters: Iterable[str] = (),
    method: str = "",
    channel: str = "",
    pay_method: str = "",
    tax_free: bool = False,
    q: str = "",
    now: datetime | None = None,
) -> "QuerySet[Order]":
    """Orders for the list: `balance_due`, `paid_sum`, `credit_sum` and `item_count` are columns
    of the one query, so the page cost does not grow with the rows. Newest first.

    `tab` is one of `TABS` (unknown = all); `filters` are keys of `FILTERS` (combined with AND,
    unknown keys ignored); `method` is a delivery method and `channel` is `online` or `store`
    (counter sales); `pay_method` (counter sales only) keeps the orders paid by that method;
    `tax_free` (counter sales only) keeps the sales with a live Tax Free record;
    `q` searches number, name, email and phone."""
    now = now or timezone.now()
    keys = set(filters)
    qs = Order.objects.all()
    qs = annotate_list_extras(annotate_balance(qs))
    if keys & {"to_confirm", "waiting_payment"}:
        qs = _with_paypal_net(qs)
    items = (
        OrderLine.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(n=Sum("qty"))
        .values("n")
    )
    qs = qs.annotate(item_count=Coalesce(Subquery(items, output_field=IntegerField()), Value(0)))

    if tab == "new":
        qs = qs.filter(status=S.NEW)
    elif tab == "confirmed":
        qs = qs.filter(status=S.CONFIRMED)
    elif tab == "shipped":
        qs = qs.filter(status__in=[S.SHIPPED, S.READY_FOR_PICKUP])

    if "to_confirm" in keys:
        qs = qs.filter(_to_confirm_q(now))
    if "waiting_payment" in keys:
        qs = qs.filter(_waiting_payment_q(now))
    if "ready_pickup" in keys:
        qs = qs.filter(status=S.READY_FOR_PICKUP)
    if "due" in keys:
        qs = qs.filter(_due_q())
    if "needs_review" in keys:
        qs = qs.filter(needs_review=True)
    if "cancel_requested" in keys:
        qs = qs.filter(open_cancel_request_q())
    if "bc_new" in keys:
        qs = qs.filter(bc_waiting_q())
    if method in METHODS:
        qs = qs.filter(delivery_method=method)
    if channel in CHANNELS:
        qs = qs.filter(channel=channel)
    if pay_method in PAY_METHODS and channel == Channel.STORE:
        qs = qs.filter(
            Exists(
                Payment.objects.filter(order_id=OuterRef("pk"), kind="payment", method=pay_method)
            )
        )
    if tax_free and channel == Channel.STORE:
        qs = qs.filter(
            Exists(TaxFreeRecord.objects.filter(order_id=OuterRef("pk")).exclude(state="cancelled"))
        )

    text = (q or "").strip()
    if text:
        compact = text.replace(" ", "")
        qs = qs.annotate(_phone_compact=Replace("phone", Value(" "), Value(""))).filter(
            Q(number__icontains=text)
            | Q(name__icontains=text)
            | Q(email__icontains=text)
            | Q(phone__icontains=text)
            | Q(_phone_compact__icontains=compact)
        )
    return qs.order_by("-created_at", "-id")


# --- Home (F01) ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class HomeCounts:
    to_confirm: int
    to_prepare: int
    to_collect_count: int
    to_collect_amount: Decimal
    deliveries: int
    cancel_requests: int
    low_stock: int
    sales_count: int
    sales_amount: Decimal
    needs_review: int  # shown to the owner only
    rate_jumps: int | None  # owner card; None when `owner=False` (not queried)


def home_counts(*, day: date, owner: bool = False, now: datetime | None = None) -> HomeCounts:
    """The Home cards. Queries: one conditional aggregate over orders, one for the money to
    collect (count and sum), one for the day's sales, low stock (stock selector), and for the
    owner the rate-jump list. No profit here (see `owner_selectors.profit_between`)."""
    now = now or timezone.now()
    counts = _with_paypal_net(Order.objects.all()).aggregate(
        to_confirm=Count("pk", filter=_to_confirm_q(now)),
        to_prepare=Count("pk", filter=Q(status=S.CONFIRMED)),
        deliveries=Count(
            "pk", filter=Q(delivery_method="express", status__in=[S.CONFIRMED, S.SHIPPED])
        ),
        cancel_requests=Count("pk", filter=open_cancel_request_q()),
        needs_review=Count("pk", filter=Q(needs_review=True)),
    )
    collect = annotate_balance(Order.objects.filter(status__in=_COLLECTABLE)).aggregate(
        n=Count("pk", filter=Q(balance_due__gt=0)),
        amount=Sum("balance_due", filter=Q(balance_due__gt=0)),
    )
    start, end = _day_window(day)
    sales = Order.objects.filter(
        status__in=_SOLD, delivered_at__gte=start, delivered_at__lt=end
    ).aggregate(n=Count("pk"), amount=Sum("total"))
    jumps = len(rates.rate_jumps(day - timedelta(days=RATE_JUMP_DAYS))) if owner else None
    return HomeCounts(
        to_confirm=counts["to_confirm"],
        to_prepare=counts["to_prepare"],
        to_collect_count=collect["n"],
        to_collect_amount=collect["amount"] or ZERO,
        deliveries=counts["deliveries"],
        cancel_requests=counts["cancel_requests"],
        low_stock=alerts.low_stock_count(),
        sales_count=sales["n"],
        sales_amount=sales["amount"] or ZERO,
        needs_review=counts["needs_review"],
        rate_jumps=jumps,
    )


# --- the counter's PayPal sales (plan-024 §8) ----------------------------------------------------
STRIP_LIMIT = 20
STRIP_PAID_WINDOW = timedelta(minutes=30)


@dataclass(frozen=True)
class CounterStripRow:
    number: str
    total: Decimal
    state: str  # "waiting" | "review" (the owner must look) | "paid" (were the goods given?)
    expires_at: datetime | None  # "waiting" only
    minutes_left: int  # "waiting" only, rounded up, never below 0
    paid_at: datetime | None  # "paid" only


def waiting_counter_sales(*, now: datetime | None = None) -> list[CounterStripRow]:
    """The "PayPal sales" strip of the counter page, one query: held sales, sales that need the
    owner (flagged, or cancelled with money still on them), and sales paid by PayPal in the last
    30 minutes. Paid ones come last (so the limit never drops one that needs attention), then
    newest first. Only a PayPal hold gives a store order a payment option."""
    now = now or timezone.now()
    unfinished = (S.NEW, S.CANCELLING, S.EXPIRED, S.CANCELLED)
    paypal = Payment.objects.filter(order_id=OuterRef("pk"), kind="payment", method="paypal")
    rows = (
        annotate_balance(Order.objects.filter(channel=Channel.STORE, payment_option="A"))
        .filter(
            Q(status=S.NEW)
            | Q(needs_review=True, status__in=unfinished)
            | Q(status=S.CANCELLING, paid_sum__gt=0)  # the owner still has to refund it
            | (Q(delivered_at__gte=now - STRIP_PAID_WINDOW) & Q(Exists(paypal)))
        )
        .order_by(Case(When(delivered_at__isnull=False, then=1), default=0), "-pk")
        .values("number", "total", "status", "needs_review", "expires_at", "delivered_at")
    )[:STRIP_LIMIT]
    out: list[CounterStripRow] = []
    for r in rows:
        if r["status"] == S.CANCELLING or (r["needs_review"] and r["status"] in unfinished):
            state = "review"
        elif r["status"] == S.NEW:
            state = "waiting"
        else:
            state = "paid"
        expires = r["expires_at"] if state == "waiting" else None
        seconds = max(0.0, (expires - now).total_seconds()) if expires else 0.0
        out.append(
            CounterStripRow(
                number=r["number"],
                total=r["total"],
                state=state,
                expires_at=expires,
                minutes_left=int(-(-seconds // 60)),
                paid_at=r["delivered_at"] if state == "paid" else None,
            )
        )
    return out


# --- today's deliveries (F11) -------------------------------------------------------------------
@dataclass(frozen=True)
class DeliveryRow:
    """An express order on the route. `order` carries `balance_due`, `paid_sum`, `credit_sum`.
    `in_flight` comes from the bulk hook (`deliveries()`); `state()` may still override it. The
    cancel request flag is read from the loaded order. The services re-check under the lock."""

    order: Order
    bal: Balance
    in_flight: bool = False
    manual_confirm: bool = True

    def state(
        self,
        *,
        role: str,
        viewer: object = None,
        in_flight: bool | None = None,
        has_live_shipment: bool = False,
    ) -> actions.ActionState:
        o = self.order
        return actions.action_state(
            o,
            role=role,
            bal=self.bal,
            in_flight=self.in_flight if in_flight is None else in_flight,
            request_open=cancel_request_is_open(o),
            manual_confirm=self.manual_confirm,
            has_live_shipment=has_live_shipment,
            viewer=viewer,
        )


def deliveries() -> list[DeliveryRow]:
    """Express orders that are Confirmed ("to take out") or Shipped ("out for delivery"), sorted by
    CAP, then street. Two queries: the orders, and one bulk query for the payments in flight."""
    qs = annotate_balance(
        Order.objects.filter(delivery_method="express", status__in=[S.CONFIRMED, S.SHIPPED])
    ).order_by("addr_cap", "addr_street", "id")
    orders = list(qs)
    busy = hooks.fire_in_flight_ids(o.pk for o in orders)
    manual = shop_selectors.get_settings().manual_confirm_enabled
    return [
        DeliveryRow(
            order=o,
            bal=Balance(
                total=o.total,
                credits=o.credit_sum,  # type: ignore[attr-defined]
                paid=o.paid_sum,  # type: ignore[attr-defined]
                paypal_net=ZERO,
            ),
            in_flight=o.pk in busy,
            manual_confirm=manual,
        )
        for o in orders
    ]


# --- record payment and counter sale ------------------------------------------------------------
def payable_orders(q: str = "", limit: int = 20) -> list[Order]:
    """Confirmed / Shipped / Ready orders with a balance above zero (the "Record payment" search),
    newest first; `q` searches number, name, email and phone."""
    qs = order_list(tab="all", filters=("due",), q=q)
    return list(qs[:limit])


@dataclass(frozen=True)
class CounterVariant:
    variant_id: int
    sku: str
    name_it: str
    name_en: str
    label_it: str
    label_en: str
    price: Decimal
    available: int
    thumb: str = ""  # stored thumb path: the variant's own photo, else the product's first


def counter_variants(q: str = "", limit: int = 20) -> list[CounterVariant]:
    """Sellable variants for the counter search: the variant, its product and its category are all
    active and the variant has a price. Matches product name, SKU or option label."""
    qs = Variant.objects.filter(
        active=True,
        product__active=True,
        product__category__active=True,
        price__isnull=False,
    ).select_related("product", "value1", "value2")
    qs = qs.annotate(
        thumb_path=Coalesce(
            NullIf(F("image__thumb"), Value("")),
            thumb_subquery("product_id"),
            output_field=CharField(),
        )
    )
    text = (q or "").strip()
    if text:
        qs = qs.filter(
            Q(product__name_it__icontains=text)
            | Q(product__name_en__icontains=text)
            | Q(sku__icontains=text)
            | Q(value1__value_it__icontains=text)
            | Q(value1__value_en__icontains=text)
            | Q(value2__value_it__icontains=text)
            | Q(value2__value_en__icontains=text)
        )
    rows = list(qs.order_by("product__name_it", "id")[:limit])
    free = available_for(v.pk for v in rows)

    def label(a: str | None, b: str | None) -> str:
        return " / ".join(p for p in (a, b) if p)

    return [
        CounterVariant(
            variant_id=v.pk,
            sku=v.sku,
            name_it=v.product.name_it,
            name_en=v.product.name_en or v.product.name_it,
            label_it=label(
                v.value1.value_it if v.value1 else "", v.value2.value_it if v.value2 else ""
            ),
            label_en=label(
                v.value1.value_en if v.value1 else "", v.value2.value_en if v.value2 else ""
            ),
            price=v.price or ZERO,
            available=free.get(v.pk, 0),
            thumb=v.thumb_path or "",
        )
        for v in rows
    ]


# --- the order page (F03) -----------------------------------------------------------------------
@dataclass(frozen=True)
class OrderPage:
    """What the order detail page needs besides the staff view. `actors` maps a user id to a
    display name (full name, else email) for every owner / staff id on the page."""

    view: OrderView
    order: Order
    bal: Balance
    actors: dict[int, str]
    in_flight: bool
    request_open: bool
    pin_blocked: bool
    customer_verified: bool
    pay_later_delivery_ok: bool
    ledger_since_cancel: bool
    manual_confirm: bool

    def state(
        self, *, role: str, viewer: object = None, has_live_shipment: bool = False
    ) -> actions.ActionState:
        return actions.action_state(
            self.order,
            role=role,
            bal=self.bal,
            in_flight=self.in_flight,
            request_open=self.request_open,
            manual_confirm=self.manual_confirm,
            has_live_shipment=has_live_shipment,
            viewer=viewer,
            customer_verified=self.customer_verified,
            pay_later_delivery_ok=self.pay_later_delivery_ok,
            pin_blocked=self.pin_blocked,
            ledger_since_cancel=self.ledger_since_cancel,
        )


def _ledger_since_cancel(order: Order) -> bool:
    """A payment or credit row was written after the cancel started (abort is then refused)."""
    last = OrderEvent.objects.filter(order_id=order.pk, type=S.CANCELLING).order_by("-id").first()
    if last is None:
        return True
    marks = last.data or {}
    return (
        Payment.objects.filter(order_id=order.pk, id__gt=marks.get("last_payment_id", 0)).exists()
        or OrderCredit.objects.filter(
            order_id=order.pk, id__gt=marks.get("last_credit_id", 0)
        ).exists()
    )


def order_page(order_id: int) -> OrderPage | None:
    """`staff_order_view` plus actor names (one query), the request state, `in_flight` (payments
    hook) and `pin_blocked`. Cost-free; the owner adds `owner_selectors.owner_costs`."""
    view = staff_order_view(order_id)
    if view is None:
        return None
    order = Order.objects.get(pk=order_id)
    ledger = view.ledger
    credits = ledger["credits"]
    bal = Balance(
        total=order.total,
        credits=credits,
        paid=ledger["paid"],
        paypal_net=_paypal_net(order_id),
    )
    ids = {
        i
        for i in (
            [order.created_by_id]
            + [e["user_id"] for e in view.events]
            + [p["recorded_by_id"] for p in view.payments]
            + [c["created_by_id"] for c in view.credits]
        )
        if i is not None
    }
    actors = {
        u.pk: (u.full_name or u.email)
        for u in User.objects.filter(pk__in=ids, role__in=[Role.OWNER, Role.STAFF]).only(
            "id", "full_name", "email"
        )
    }
    verified = bool(
        order.user_id
        and CustomerProfile.objects.filter(
            user_id=order.user_id,
            verified=True,
            user__is_active=True,
            user__erased_at__isnull=True,
            user__role=Role.CUSTOMER,
        ).exists()
    )
    pay_later_ok = (
        order.status == S.NEW
        and order.payment_option in ("A", "B")
        and rules.delivery_reason(order.delivery_method or "", order.addr_cap, settings_snapshot())
        is None
    )
    return OrderPage(
        view=view,
        order=order,
        bal=bal,
        actors=actors,
        in_flight=hooks.fire_has_payment_in_flight(order),
        request_open=cancel_request_is_open(order),
        pin_blocked=(
            order.delivery_method == "pickup"
            and order.pin_failures >= settings.PICKUP_PIN_MAX_FAILURES
        ),
        customer_verified=verified,
        pay_later_delivery_ok=pay_later_ok,
        ledger_since_cancel=order.status == S.CANCELLING and _ledger_since_cancel(order),
        manual_confirm=shop_selectors.get_settings().manual_confirm_enabled,
    )


def _paypal_net(order_id: int) -> Decimal:
    return (
        Payment.objects.filter(order_id=order_id, method="paypal").aggregate(s=Sum(SIGNED_AMOUNT))[
            "s"
        ]
        or ZERO
    )


# --- Tax Free (plan-023) -----------------------------------------------------------------------
@dataclass(frozen=True)
class TaxFreeRow:
    sale_date: datetime
    number: str
    total: Decimal
    net_total: Decimal  # the total after credits (the amount the sale stands at now)
    operator: str
    form_number: str
    state: str
    validated_at: datetime | None
    recorded_at: datetime


def tax_free_month(year: int, month: int, *, limit: int | None = None) -> list[TaxFreeRow]:
    """Every Tax Free record (cancelled ones too, the state says so) of the sales made in the
    calendar month, oldest first, in one query; with `limit`, the first `limit` only. Owner-only:
    for the commercialista."""
    first = date(year, month, 1)
    after = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    start, _ = _day_window(first)
    end, _ = _day_window(after)
    credits = (
        OrderCredit.objects.filter(order_id=OuterRef("order_id"))
        .order_by()
        .values("order_id")
        .annotate(s=Sum("amount"))
        .values("s")
    )
    rows = (
        TaxFreeRecord.objects.filter(order__created_at__gte=start, order__created_at__lt=end)
        .select_related("order")
        .only(
            "operator",
            "operator_other",
            "form_number",
            "state",
            "validated_at",
            "created_at",
            "order__number",
            "order__total",
            "order__created_at",
        )
        .annotate(credit_sum=Coalesce(Subquery(credits, output_field=_MONEY), Value(ZERO)))
        .order_by("order__created_at", "id")
    )
    if limit is not None:
        rows = rows[: max(limit, 0)]
    return [
        TaxFreeRow(
            sale_date=r.order.created_at,
            number=r.order.number,
            total=r.order.total,
            net_total=r.order.total - r.credit_sum,
            operator=r.operator_other or r.operator,
            form_number=r.form_number,
            state=r.state,
            validated_at=r.validated_at,
            recorded_at=r.created_at,
        )
        for r in rows
    ]


def tax_free_records(order_id: int) -> list[TaxFreeRecord]:
    """The records of one order, newest first (the detail card)."""
    return list(TaxFreeRecord.objects.filter(order_id=order_id).order_by("-id"))
