"""Pay a purchase's supplier later, in parts, and void a payment (plan-018).

Same lock order as every purchase change (H4): the Purchase row first. Who may: the people inside
the edit window (S3: the owner at any time, the author for 24 h), who are also the people who see
the amounts (D3). Error messages carry no amount (S2).
"""

from datetime import date as date_type
from decimal import Decimal
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from .. import rules
from ..errors import DuplicateEntryError, LockedError, PermissionDeniedError, ValidationFailed
from ..models import Purchase, PurchasePayment
from ._common import SYSTEM, Actor, fresh_actor, log, require_actor
from .pay_state import (
    MAX_PAYMENTS,
    check_method,
    check_payment_amount,
    clean_reference,
    insert_payment,
    money_state,
    refresh_pay_state,
)
from .purchases import author_id, check_date, check_may_change, clean_reason


def _replay(entry_key: UUID, actor: Actor, purchase_id: int) -> PurchasePayment | None:
    """S5: a key is found only among the caller's own payments of this purchase. Another user's
    key, or one of the caller's keys used on another purchase, is a 409 that reveals nothing."""
    row = PurchasePayment.objects.filter(entry_key=entry_key).first()
    if row is None:
        return None
    if row.created_by_id != author_id(actor) or row.purchase_id != purchase_id:
        raise DuplicateEntryError(gettext_noop("This entry was already used."))
    return row


def _check_paid_on(value: date_type) -> date_type:
    try:
        return check_date(value)
    except ValidationFailed as exc:  # the same rule as a purchase date, shown at its own field
        raise ValidationFailed(errors={"paid_on": exc.errors.get("date", [])}) from exc


def _lock(purchase_id: int, actor: Actor | None, what: str) -> tuple[Purchase, Actor]:
    purchase = Purchase.objects.select_for_update(of=("self",)).get(pk=purchase_id)
    who = fresh_actor(actor)
    if who is SYSTEM:
        raise PermissionDeniedError(what)
    return purchase, who


def add_payment(
    purchase_id: int,
    *,
    actor: Actor | None,
    entry_key: UUID,
    paid_on: date_type,
    method: str,
    amount: Decimal,
    reference: str = "",
) -> tuple[PurchasePayment, bool]:
    """Record a payment: (payment, created). The same key from the same user on the same purchase
    returns the first payment with created=False (a double tap). Raises PermissionDeniedError,
    LockedError (window closed, voided, nothing due, excl. IVA without a bill total),
    DuplicateEntryError, ValidationFailed (amount above the due, bad date, type or reference)."""
    require_actor(actor)
    if not isinstance(entry_key, UUID):
        raise TypeError("entry_key must be a UUID")
    if (found := _replay(entry_key, actor, purchase_id)) is not None:  # type: ignore[arg-type]
        return found, False
    value = check_payment_amount(amount)
    check_method(method)
    ref = clean_reference(reference)
    _check_paid_on(paid_on)
    with transaction.atomic():
        purchase, who = _lock(purchase_id, actor, gettext_noop("A person must record a payment."))
        # A second tap waited on the lock while the first one committed: it gets the first payment,
        # not "nothing is due".
        if (found := _replay(entry_key, who, purchase_id)) is not None:
            return found, False
        check_may_change(purchase, who)
        if not purchase.rates_include_vat and purchase.bill_total is None:
            raise LockedError(
                gettext_noop("Set the bill total first: the rates of this purchase exclude IVA.")
            )
        payable, paid = money_state(purchase.pk)
        left = rules.due(payable, paid)
        if left <= 0:
            raise LockedError(gettext_noop("Nothing is due on this purchase."))
        if value > left:
            raise ValidationFailed(
                errors={"amount": [gettext_noop("This is more than what is due.")]}
            )
        if PurchasePayment.objects.filter(purchase_id=purchase.pk).count() >= MAX_PAYMENTS:
            raise ValidationFailed(
                errors={"amount": [gettext_noop("This purchase has too many payments.")]}
            )
        payment = insert_payment(
            purchase,
            who=who,
            entry_key=entry_key,
            paid_on=paid_on,
            method=method,
            amount=value,
            reference=ref,
        )
        if payment is None:
            found = _replay(entry_key, who, purchase_id)
            if found is None:
                raise RuntimeError("entry_key conflict without a row")
            return found, False
        refresh_pay_state(purchase, touch=True)
        log(
            who,
            "stock.purchase_payment_added",
            object_type="stock.purchase",
            object_id=purchase.pk,
            data={
                "payment_id": payment.pk,
                "method": method,
                "amount": str(value),
                "paid_on": paid_on.isoformat(),
            },
        )
    return payment, True


def void_payment(
    purchase_id: int, payment_id: int, *, actor: Actor | None, reason: str
) -> tuple[PurchasePayment, bool]:
    """Void one live payment of the purchase: (payment, voided now). A payment voided before
    returns created=False. A payment of another purchase raises PurchasePayment.DoesNotExist. A
    part of a supplier payment raises LockedError: void the supplier payment instead."""
    require_actor(actor)
    text = clean_reason(reason)
    with transaction.atomic():
        purchase, who = _lock(purchase_id, actor, gettext_noop("A person must void a payment."))
        check_may_change(purchase, who)
        payment = PurchasePayment.objects.select_for_update(of=("self",)).get(
            purchase_id=purchase.pk, pk=payment_id
        )
        if payment.supplier_payment_id is not None:  # plan-020: only the whole payment is voided
            raise LockedError(
                gettext_noop("This is part of a supplier payment: void that payment.")
            )
        if payment.voided_at is not None:
            return payment, False
        now = timezone.now()
        PurchasePayment.objects.filter(pk=payment.pk).update(
            voided_at=now, voided_by=who, void_reason=text
        )
        payment.voided_at, payment.voided_by, payment.void_reason = now, who, text
        refresh_pay_state(purchase, touch=True)
        log(
            who,
            "stock.purchase_payment_voided",
            object_type="stock.purchase",
            object_id=purchase.pk,
            data={"payment_id": payment.pk, "amount": str(payment.amount)},
        )
    return payment, True
