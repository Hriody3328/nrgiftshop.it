"""Small builders shared by the purchase return, refund and race tests (plan-021)."""

import uuid
from decimal import Decimal
from typing import Any

from apps.stock.models import PurchaseReturn, StockLot, SupplierPayment
from apps.stock.services.refunds import add_refund
from apps.stock.services.returns import ReturnLineInput, receive_return

from .purchase_helpers import lot_of, receive, today

D = Decimal


def buy(owner: Any, supplier: Any, variant: Any, qty: int = 5, cost: str = "4.00", **kw: Any):
    """A purchase from the supplier (one line); returns (purchase, its lot)."""
    purchase = receive(owner, (variant, qty, cost), supplier_id=supplier.pk, **kw)
    return purchase, lot_of(purchase, variant)


def item(lot: StockLot, qty: int, rate: str | Decimal | None = None) -> ReturnLineInput:
    """A posted return line; the rate defaults to the lot's own (what the page showed)."""
    lot.refresh_from_db()
    return ReturnLineInput(lot.pk, qty, lot.unit_cost if rate is None else D(rate))


def make_return(owner: Any, supplier: Any, *items: ReturnLineInput, **kw: Any) -> PurchaseReturn:
    """Receive a return of the given lines; returns it (asserts it was created)."""
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("date", today())
    ret, created = receive_return(actor=owner, supplier_id=supplier.pk, lines=list(items), **kw)
    assert created
    return ret


def header_of(ret: PurchaseReturn) -> SupplierPayment:
    return SupplierPayment.objects.get(purchase_return=ret)


def refund(owner: Any, supplier: Any, amount: str, **kw: Any):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("paid_on", today())
    kw.setdefault("method", "cash")
    row, created = add_refund(supplier.pk, actor=owner, amount=D(amount), **kw)
    assert created
    return row
