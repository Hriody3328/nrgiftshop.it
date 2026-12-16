"""Builders for the GDPR tests (T40-T47): a customer with finished orders, ledger rows and
PayPal attempts, inserted straight through the ORM."""

import uuid
from datetime import timedelta
from decimal import Decimal

from allauth.account.models import EmailAddress
from django.utils import timezone

from apps.accounts.models import User
from apps.catalogue.models import Variant
from apps.orders.models import Order, OrderCredit, OrderEvent, Payment
from apps.orders.tests.factories import make_line, make_order, make_payment
from apps.orders.tests.svc import make_customer
from apps.payments.models import PaymentAttempt

D = Decimal


def verified_customer() -> User:
    """A registered customer whose account email is a verified allauth address."""
    user = make_customer()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


def personal_order(who: User, variant: Variant, *, status: str = "delivered", **kw) -> Order:
    """A finished online order full of personal data, paid in cash (balance 0)."""
    values = {
        "user": who,
        "email": who.email,
        "name": "Maria Rossi",
        "phone": "+39 333 1234567",
        "status": status,
        "addr_recipient": "Maria Rossi",
        "addr_street": "Via Roma 1",
        "addr_cap": "50100",
        "addr_city": "Firenze",
        "addr_province": "FI",
        "addr_phone": "333",
        "addr_notes": "ring twice",
        "access_token_hash": "TOKENHASHSENTINEL",
        "token_expires_at": timezone.now() + timedelta(days=5),
        "pay_token_hash": "PAYTOKENSENTINEL",
        "cancel_request_reason": "REQREASON",
        "placed_ip_key": "IPKEYSENTINEL",
        "placed_session_hash": "SESSHASHSENTINEL",
    }
    if status == "delivered":
        values["delivered_at"] = timezone.now() - timedelta(days=40)
    values.update(kw)
    order = make_order(**values)
    make_line(order, variant, gift_note="Auguri Maria")
    return order


def pay_cash(order: Order, amount: Decimal | None = None) -> Payment:
    return make_payment(order, amount=amount if amount is not None else order.total)


def pay_paypal(order: Order, *, days_old: int = 200, capture_id: str | None = None) -> Payment:
    """A verified PayPal capture for the whole total, created `days_old` days ago."""
    return Payment.objects.create(
        order=order,
        kind="payment",
        method="paypal",
        amount=order.total,
        paypal_capture_id=capture_id or uuid.uuid4().hex[:30],
        verified_at=timezone.now(),
        created_at=timezone.now() - timedelta(days=days_old),
    )


def credit(order: Order, amount: Decimal) -> OrderCredit:
    return OrderCredit.objects.create(order=order, amount=amount, reason="test credit")


def event(order: Order, type: str, **data) -> OrderEvent:
    return OrderEvent.objects.create(order=order, type=type, data=data, reason="REASONSENTINEL")


_seq = iter(range(1, 10_000))


def attempt(order: Order, status: str, **kw) -> PaymentAttempt:
    n = next(_seq)
    values = {
        "order": order,
        "purpose": "full",
        "amount": order.total,
        "seq": n,
        "invoice_id": f"{order.number}-{n}",
        "status": status,
        "expires_at": timezone.now() + timedelta(hours=1),
    }
    values.update(kw)
    return PaymentAttempt.objects.create(**values)
