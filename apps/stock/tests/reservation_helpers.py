"""Test helpers: put units on hold with real reservation rows.

The deferred DB invariant needs `reserved` = Σ qty of the active `StockReservation` rows, so a
test can no longer just `update(reserved=N)`. Models of `orders` are looked up through the app
registry: stock never imports `apps.orders` (layer contract).
"""

from decimal import Decimal

from django.apps import apps
from django.db.models import F

from apps.catalogue.models import Variant
from apps.stock.models import ReservationStatus, StockReservation, VariantStock


def _order_line(variant: Variant, qty: int):
    order_model = apps.get_model("orders", "Order")
    line_model = apps.get_model("orders", "OrderLine")
    price = Decimal("10.00")
    order = order_model.objects.create(
        email="hold@example.test",
        delivery_method="pickup",
        payment_option="A",
        subtotal=price * qty,
        total=price * qty,
    )
    return line_model.objects.create(
        order=order,
        variant=variant,
        product_name_it="Hold",
        sku=variant.sku,
        qty=qty,
        list_price=price,
        unit_price=price,
    )


def hold_stock(variant: Variant, qty: int, *, parts: int = 1) -> list[StockReservation]:
    """Reserve `qty` units in `parts` reservation rows (one order line each) and raise the
    counter, the way `reserve()` will."""
    sizes = [qty // parts + (1 if i < qty % parts else 0) for i in range(parts)]
    rows = [
        StockReservation.objects.create(
            order_line=_order_line(variant, size), variant=variant, qty=size
        )
        for size in sizes
        if size
    ]
    VariantStock.objects.filter(pk=variant.pk).update(reserved=F("reserved") + qty)
    return rows


def settle_held(rows: list[StockReservation], status: str = ReservationStatus.CONSUMED) -> None:
    """Mark reservations done (the counters were already lowered by the code under test)."""
    for row in rows:
        StockReservation.objects.filter(pk=row.pk).update(status=status)
