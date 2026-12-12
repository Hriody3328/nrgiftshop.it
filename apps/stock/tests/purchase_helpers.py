"""Small builders shared by the purchase, edit, selector and race tests."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from apps.stock.models import Purchase, StockLot
from apps.stock.services.purchase_edit import LineEdit
from apps.stock.services.purchases import LineInput, receive_purchase


def receive(actor: Any, *items: tuple[Any, int, str], **kw: Any) -> Purchase:
    """Receive a purchase of (variant, qty, unit_cost) items; returns the purchase."""
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("supplier_id", None)
    kw.setdefault("date", timezone.localdate())
    lines = [LineInput(v.pk, qty, Decimal(cost)) for v, qty, cost in items]
    purchase, created = receive_purchase(actor=actor, lines=lines, **kw)
    assert created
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
