"""Small builders shared by the purchase, edit, selector and race tests."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.stock.models import Purchase, StockLot
from apps.stock.services.purchase_edit import LineEdit
from apps.stock.services.purchase_payments import add_payment
from apps.stock.services.purchases import LineInput, receive_purchase


@dataclass(frozen=True)
class PaymentInput:
    """Test shorthand. plan-020 removed "Paid now" from `receive_purchase`: `receive(payment=...)`
    now receives the purchase and then pays it with `add_payment` (dated the purchase date).
    `amount=None` pays the whole payable."""

    method: str
    amount: Decimal | None = None
    reference: str = ""


def receive(actor: Any, *items: tuple[Any, int, str], **kw: Any) -> Purchase:
    """Receive a purchase of (variant, qty, unit_cost) items; returns the purchase. `payment=`
    (a `PaymentInput`) pays it afterwards, as the purchase page does."""
    payment: PaymentInput | None = kw.pop("payment", None)
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("supplier_id", None)
    kw.setdefault("date", timezone.localdate())
    lines = [LineInput(v.pk, qty, Decimal(cost)) for v, qty, cost in items]
    purchase, created = receive_purchase(actor=actor, lines=lines, **kw)
    assert created
    if payment is not None:
        bill = kw.get("bill_total")
        payable = (
            bill if bill is not None else sum((i.qty * i.unit_cost for i in lines), Decimal(0))
        )
        amount = payable if payment.amount is None else payment.amount
        if amount > 0:
            add_payment(
                purchase.pk,
                actor=actor,
                entry_key=uuid.uuid4(),
                paid_on=purchase.date,
                method=payment.method,
                amount=amount,
                reference=payment.reference,
            )
            purchase.refresh_from_db()
    return purchase


def post_lines(purchase: Purchase) -> list[LineEdit]:
    """The edit form as it would be posted untouched: every live line with its values."""
    return [
        LineEdit(ln.pk, ln.variant_id, ln.qty, ln.unit_cost)
        for ln in purchase.lines.filter(voided_at__isnull=True).order_by("position", "id")
    ]


def edit_kwargs(purchase: Purchase, **over: Any) -> dict[str, Any]:
    """Keyword arguments of an unchanged `update_purchase` call (fresh `loaded_at`)."""
    purchase.refresh_from_db()
    base: dict[str, Any] = {
        "loaded_at": purchase.updated_at,
        "supplier_id": purchase.supplier_id,
        "date": purchase.date,
        "invoice_ref": purchase.invoice_ref,
        "note": purchase.note,
        "lines": post_lines(purchase),
    }
    base.update(over)
    return base


def set_created_at(purchase: Purchase, when: datetime) -> None:
    """Pin created_at (a default, so a fake clock cannot reach it) and keep updated_at fresh."""
    Purchase.objects.filter(pk=purchase.pk).update(created_at=when)
    purchase.refresh_from_db()


def lot_of(purchase: Purchase, variant: Any) -> StockLot:
    return StockLot.objects.get(purchase_line__purchase=purchase, variant=variant)


def today() -> date:
    return timezone.localdate()
