"""Builders for the order-service tests: real stock, real placement, simulated PayPal rows."""

import itertools
import uuid
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Address as SavedAddress
from apps.accounts.models import CustomerProfile, User
from apps.accounts.selectors import customer_level
from apps.catalogue.models import Product, Variant
from apps.orders import hooks
from apps.orders.fingerprint import make_fingerprint
from apps.orders.models import Order, Payment
from apps.orders.pricing import CustomerRef, QuoteItem, quote
from apps.orders.selectors import build_context
from apps.orders.services import lifecycle
from apps.orders.services._common import lock_order
from apps.orders.services.placement import (
    Address,
    Contact,
    Placed,
    PlaceOrderInput,
    place_order,
)
from apps.stock import checks
from apps.stock.services.adjustments import adjust_stock

D = Decimal
_n = itertools.count(1)


def stock_up(owner: User, variant: Variant, qty: int, cost: str = "5.00") -> None:
    Product.objects.filter(pk=variant.product_id).update(active=True)
    on_hand = _on_hand(variant.pk)
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="add",
        expected_on_hand=on_hand,
        note="test stock",
        qty=qty,
        unit_cost=D(cost),
    )


def _on_hand(variant_id: int) -> int:
    from apps.stock.models import VariantStock

    return (
        VariantStock.objects.filter(variant_id=variant_id).values_list("on_hand", flat=True).first()
        or 0
    )


def make_customer(*, verified: bool = False, registered: bool = True) -> User:
    n = next(_n)
    user = User.objects.create_user(f"cust{n}@example.test", "pw-Str0ng!pass", role="customer")
    if registered:
        user.full_name = "Maria Rossi"
        user.save(update_fields=["full_name"])
        CustomerProfile.objects.update_or_create(user=user, defaults={"phone": "+39 333 1234567"})
        # Registered needs a saved address too (plan-007).
        SavedAddress.objects.create(
            user=user,
            recipient_name="Maria Rossi",
            street="Via Roma 1",
            cap="50100",
            city="Firenze",
            province="FI",
            is_default=True,
        )
    if verified:
        from apps.accounts.actors import SYSTEM
        from apps.accounts.services import grant_verified

        grant_verified(user, "owner", actor=SYSTEM)
    return user


def items_of(*pairs: tuple[Variant, int], **kw: Any) -> tuple[QuoteItem, ...]:
    return tuple(QuoteItem(v.pk, qty, **kw) for v, qty in pairs)


def customer_ref(user: User | None, email: str) -> CustomerRef:
    """The same identity `place_order` builds: the account email and the order email."""
    emails = [*([user.email.strip().lower()] if user is not None and user.email else []), email]
    return CustomerRef(
        user_id=user.pk if user is not None else None,
        emails=tuple(dict.fromkeys(e for e in emails if e)),
    )


def fingerprint_for(
    items: tuple[QuoteItem, ...],
    *,
    option: str,
    delivery: str,
    cap: str,
    user: User | None,
    coupon_code: str = "",
    email: str = "buyer@example.test",
) -> str:
    ctx = build_context(
        items,
        delivery_method=delivery,
        cap=cap if delivery != "pickup" else "",
        payment_option=option,
        level=customer_level(user),
        coupon_code=coupon_code,
        customer=customer_ref(user, email),
    )
    return make_fingerprint(quote(items, ctx))


def place(
    *pairs: tuple[Variant, int],
    option: str = "A",
    delivery: str = "standard",
    user: User | None = None,
    ip: str = "ip-1",
    session: str = "sess-1",
    key: str | None = None,
    cap: str = "50100",
    email: str = "buyer@example.test",
    fingerprint: str | None = None,
    items: tuple[QuoteItem, ...] | None = None,
    coupon_code: str = "",
) -> Placed:
    items = items or items_of(*pairs)
    fp = fingerprint or fingerprint_for(
        items,
        option=option,
        delivery=delivery,
        cap=cap,
        user=user,
        coupon_code=coupon_code,
        email=email,
    )
    address = (
        Address()
        if delivery == "pickup"
        else Address(recipient="Maria", street="Via Roma 1", cap=cap, city="Firenze", province="FI")
    )
    return place_order(
        PlaceOrderInput(
            items=items,
            contact=Contact(email=email, name="Buyer", phone="333"),
            address=address,
            delivery_method=delivery,
            payment_option=option,
            language="it",
            checkout_key=key or uuid.uuid4().hex,
            quote_fingerprint=fp,
            terms_version="1",
            privacy_version="1",
            placed_ip_key=ip,
            placed_session_hash=session,
            user=user,
            coupon_code=coupon_code,
        )
    )


def paypal_in(order: Order, amount: str | Decimal) -> Order:
    """What plan-006 will do after its gate: a verified PayPal row, then the ledger hook."""
    with transaction.atomic():
        locked = lock_order(order.pk)
        Payment.objects.create(
            order=locked,
            kind="payment",
            method="paypal",
            amount=D(amount),
            paypal_capture_id=uuid.uuid4().hex[:30],
            verified_at=timezone.now(),
        )
        hooks.fire_on_ledger_changed(locked)
    order.refresh_from_db()
    return order


def paypal_row(order: Order, kind: str, amount: str | Decimal) -> Payment:
    """A raw PayPal row of any kind (refund / reversal / reinstatement need a related row)."""
    extra: dict[str, Any] = {}
    paypal_rows = Payment.objects.filter(order=order, method="paypal")
    if kind == "refund":
        extra = {"paypal_refund_id": uuid.uuid4().hex[:30]}
    elif kind == "payment":
        extra = {"paypal_capture_id": uuid.uuid4().hex[:30], "verified_at": timezone.now()}
    else:
        extra = {"paypal_event_key": uuid.uuid4().hex}
    if kind in ("reversal", "refund"):
        extra["related_payment"] = paypal_rows.filter(kind="payment").first()
    elif kind == "reinstatement":  # a reinstatement undoes a reversal (DB guard)
        extra["related_payment"] = paypal_rows.filter(kind="reversal").last()
    return Payment.objects.create(
        order=order, kind=kind, method="paypal", amount=D(amount), **extra
    )


def confirmed_c(owner: User, staff: User, variant: Variant, qty: int = 2, **kw: Any) -> Order:
    """A confirmed pay-later pickup order (C needs a Verified account)."""
    buyer = make_customer(verified=True)
    placed = place((variant, qty), option="C", delivery="pickup", user=buyer, **kw)
    return lifecycle.confirm_c(placed.order, actor=staff)


def assert_stock_ok() -> None:
    assert checks.run_checks() == []


def confirmed_c_express(owner: User, staff: User, variant: Variant, qty: int = 2) -> Order:
    """A confirmed pay-later EXPRESS order (not pickup), for the ship / delivery tests."""
    from apps.shop.models import CapKind, CapZone

    CapZone.objects.get_or_create(kind=CapKind.EXPRESS, cap="50100")
    CapZone.objects.get_or_create(kind=CapKind.COD, cap="50100")
    buyer = make_customer(verified=True)
    placed = place((variant, qty), option="C", delivery="express", cap="50100", user=buyer)
    return lifecycle.confirm_c(placed.order, actor=staff)
