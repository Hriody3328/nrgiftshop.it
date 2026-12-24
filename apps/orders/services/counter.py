"""Counter sale (V27, BRD 02 §8): an order created already Delivered, channel `store`.

One transaction: price, the Order row, then ONE `lock_stock` and `sell_unreserved` (units held by
other orders are never touched), the cost rows, exactly one non-PayPal payment equal to the
total, `on_delivered`. An optional coupon code is priced by the registered coupon provider and
reserved + consumed in the same transaction (plan-011 K20); offers apply through the
registered offer provider, reserved + consumed in the same transaction.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from apps.accounts.models import Role, User
from apps.core.privacy import ERASED_DOMAIN
from apps.stock.models import MAX_QTY
from apps.stock.services import reservations

from .. import hooks, pricing_providers
from ..errors import (
    CouponRefused,
    Msg,
    PermissionDeniedError,
    PriceChanged,
    QuoteRefused,
    ValidationFailed,
)
from ..models import MAX_LINE_UNITS, MAX_MONEY, Order, OrderStatus
from ..pricing import CustomerRef, Quote, QuoteItem, quote
from ..selectors import build_context
from ._common import actor_role, add_event, fresh_actor, log, stock_for
from ._lines import create_lines
from .ledger import insert_staff_payment, parse_method, parse_reference
from .lifecycle import record_costs
from .placement import _advisory_locks, lock_placement_keys

COUNTER_SLOTS = ("base", "offer", "coupon")  # no shipping, no deposit at the counter


@dataclass(frozen=True)
class CounterContact:
    """Optional quick contact typed at the counter (plan-022 AC9). Stored on the store order at
    INSERT (the Order trigger forbids setting an email later). A linked customer account
    overrides it, and it NEVER enters `CustomerRef` (personal coupons need a linked account)."""

    name: str = ""
    phone: str = ""
    email: str = ""


def _clean_contact(contact: CounterContact | None) -> tuple[str, str, str]:
    """(name, phone, email) trimmed and checked; the email is lower-cased. Blank is fine."""
    if contact is None:
        return "", "", ""
    name = " ".join(contact.name.replace("\x00", " ").split())
    phone = " ".join(contact.phone.replace("\x00", " ").split())
    email = contact.email.replace("\x00", "").strip().lower()
    errors: dict[str, list[str]] = {}
    if len(name) > 150:
        errors["name"] = [Msg(gettext_noop("This text is too long."))]
    if len(phone) > 30:
        errors["phone"] = [Msg(gettext_noop("This text is too long."))]
    if email:
        try:
            validate_email(email)
            if len(email) > 254 or email.endswith(ERASED_DOMAIN):
                raise ValidationError("bad")
        except ValidationError:
            errors["email"] = [Msg(gettext_noop("Enter a valid email address."))]
        else:
            # a staff or owner address would hand that person's data rights to a stranger's sale
            if User.objects.filter(email__iexact=email, role__in=(Role.STAFF, Role.OWNER)).exists():
                errors["email"] = [Msg(gettext_noop("Use the customer's own email."))]
    if errors:
        raise ValidationFailed(errors=errors)
    return name, phone, email


def _linked_contact(customer: User) -> tuple[str, str, str]:
    """The linked account's own name, phone (profile) and email: they replace typed values."""
    profile = getattr(customer, "customer_profile", None)
    phone = (getattr(profile, "phone", "") or "").strip()
    return (customer.full_name or "").strip(), phone, (customer.email or "").strip().lower()


@dataclass(frozen=True)
class CounterPayment:
    method: str
    reference: str = ""


def counter_quote(
    lines: Sequence[QuoteItem], *, coupon_code: str = "", customer: CustomerRef | None = None
) -> Quote:
    """The pure counter price (no refusal, no writes): the same code `create_counter_sale` uses,
    so the live preview and the sale agree. Inspect `refusal_codes(q)` before selling. With a
    `coupon_code` read `q.coupon_error` too. `customer` identifies a linked customer account (per
    customer and personal coupons need one); None is "no customer at the counter", which is final
    (an empty `CustomerRef`), never "pending"."""
    items = tuple(lines)
    ctx = build_context(
        items,
        delivery_method="pickup",
        cap="",
        payment_option="A",
        coupon_code=coupon_code,
        customer=customer if customer is not None else CustomerRef(),  # K20: nobody, final
    )
    # Availability is decided under the lock by `sell_unreserved`, not by this early read, so the
    # quote sees "plenty" and prices every line.
    # A shop counter is not the online hoarding case, so the online caps are lifted to the DB limit.
    plenty = {k: replace(v, available=MAX_QTY) for k, v in ctx.variants.items()}
    roomy = replace(ctx.settings, max_line_qty=MAX_LINE_UNITS, max_order_units=MAX_LINE_UNITS)
    providers = tuple(p for p in pricing_providers.get_providers() if p.name in COUNTER_SLOTS)
    return quote(items, replace(ctx, variants=plenty, settings=roomy), providers=providers)


def refusal_codes(q: Quote) -> tuple[str, ...] | None:
    """Why the quote cannot be sold (possibly an empty tuple, e.g. no lines); None when it can."""
    codes = tuple(ln.error for ln in q.lines if ln.error)
    if not q.lines or codes or q.order_errors or not 0 < q.total < MAX_MONEY:
        return codes + q.order_errors
    return None


def _check_customer(customer: User) -> None:
    """The linked customer must be a live customer account: not the actor (checked by the
    caller), role customer, active, not erased."""
    live = User.objects.filter(pk=customer.pk).first()
    if live is None or live.role != Role.CUSTOMER or not live.is_active or live.erased_at:
        raise ValidationFailed(
            errors={"customer": [Msg(gettext_noop("Choose an active customer account."))]}
        )


class CounterSale(NamedTuple):
    order: Order
    replayed: bool  # True: the `sale_key` had already made this order, nothing was written


def create_counter_sale(
    lines: Sequence[QuoteItem],
    payment: CounterPayment,
    *,
    actor: User,
    customer: User | None = None,
    contact: CounterContact | None = None,
    coupon_code: str = "",
    sale_key: str = "",
    expected_total: Decimal | None = None,
) -> Order:
    """`place_counter_sale` for callers that only need the order."""
    return place_counter_sale(
        lines,
        payment,
        actor=actor,
        customer=customer,
        contact=contact,
        coupon_code=coupon_code,
        sale_key=sale_key,
        expected_total=expected_total,
    ).order


def place_counter_sale(
    lines: Sequence[QuoteItem],
    payment: CounterPayment,
    *,
    actor: User,
    customer: User | None = None,
    contact: CounterContact | None = None,
    coupon_code: str = "",
    sale_key: str = "",
    expected_total: Decimal | None = None,
) -> CounterSale:
    """With a `sale_key` (UUID hex) a replay returns the first order unchanged (R3), flagged
    `replayed`: the advisory
    lock and the key lookup come BEFORE the quote, so an offer that ended in between cannot make
    a replay fail or create a second sale. `expected_total` (what the screen showed) is compared
    with the fresh quote: a mismatch raises `PriceChanged` and nothing is written."""
    if actor_role(actor) not in ("staff", "owner"):
        raise ValueError("a counter sale needs a staff or owner user")
    key = ""
    if sale_key:
        try:
            key = UUID(sale_key).hex
        except ValueError:
            raise ValidationFailed(
                errors={"sale_key": [Msg(gettext_noop("This sale key is not valid."))]}
            ) from None
    staff_method = parse_method(payment.method)
    reference = parse_reference(staff_method, payment.reference)
    items = tuple(lines)
    # A linked account overrides the typed contact (and the typed values are then not even checked).
    typed = _clean_contact(contact if customer is None else None)
    with transaction.atomic():
        if typed[2]:  # step 0: serialise with a privacy erase of this email, before the key lookup
            lock_placement_keys(emails=[typed[2]])
        if key:
            _advisory_locks([key], prefix="sk:")  # lock step 0; `sk:` never meets checkout `ck:`
            done = Order.objects.filter(checkout_key=f"store:{actor.pk}:{key}").first()
            if done is not None:
                return CounterSale(done, replayed=True)
        who = fresh_actor(actor)
        if customer is not None:
            fresh_actor(actor, owner_only=True, what="Linking a counter sale to a customer")
            same_email = (customer.email or "").lower() == (actor.email or "").lower()
            if customer.pk == actor.pk or same_email:
                raise PermissionDeniedError(
                    Msg(gettext_noop("You cannot do this on your own order; ask a colleague."))
                )
            _check_customer(customer)
        ref = (
            CustomerRef(
                user_id=customer.pk,
                emails=tuple(e for e in {(customer.email or "").strip().lower()} if e),
            )
            if customer is not None
            else None
        )
        q = counter_quote(items, coupon_code=coupon_code, customer=ref)
        if coupon_code.strip() and not q.coupon_code:  # K20: a code that did not apply is refused
            raise CouponRefused(code=q.coupon_error or "invalid")
        codes = refusal_codes(q)
        if codes is not None:
            raise QuoteRefused(Msg(gettext_noop("These items cannot be sold.")), codes=codes)
        if expected_total is not None and q.total != expected_total:
            raise PriceChanged(
                Msg(gettext_noop("The price changed. Check the new total.")), quote=q
            )
        now = timezone.now()
        name, phone, email = _linked_contact(customer) if customer is not None else typed
        order = Order.objects.create(
            channel="store",
            status=OrderStatus.DELIVERED,
            user=customer,
            name=name,
            phone=phone,
            email=email or None,
            subtotal=q.subtotal,
            savings=q.savings,
            coupon_code=q.coupon_code,
            coupon_discount=q.coupon_discount,
            shipping_fee=Decimal("0.00"),
            total=q.total,
            deposit_amount=Decimal("0.00"),
            delivered_at=now,
            created_by=who if isinstance(who, User) else None,
            checkout_key=f"store:{actor.pk}:{key}" if key else None,
        )
        create_lines(order, q.lines)
        stocks = stock_for(order)
        taken = reservations.sell_unreserved(
            [reservations.LineQty(ln.pk, ln.variant_id, ln.qty) for ln in order.lines.all()],
            stocks,
            user=who,
        )
        for provider in pricing_providers.get_providers():  # lock step 5, then consume at once
            provider.reserve(order, q)
        for provider in pricing_providers.get_providers():
            provider.consume(order)
        record_costs(order, taken)
        insert_staff_payment(order, staff_method, q.total, reference, who)
        add_event(order, "counter_sale", actor=who, to_status=OrderStatus.DELIVERED)
        log(who, "order.counter_sale", order, {"method": staff_method.value})
        hooks.fire_on_ledger_changed(order)
        hooks.fire_on_delivered(order)
        return CounterSale(order, replayed=False)
