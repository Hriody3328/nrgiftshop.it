"""Plain helpers that insert orders and ledger rows straight through the ORM (the services come
in later builds). Defaults give a valid online order of one line."""

from decimal import Decimal

from apps.catalogue.models import Variant
from apps.orders.models import Order, OrderLine, Payment

D = Decimal


def make_order(**kw) -> Order:
    subtotal = kw.pop("subtotal", D("50.00"))
    coupon_discount = kw.pop("coupon_discount", D("0.00"))
    shipping_fee = kw.pop("shipping_fee", D("5.90"))
    values = {
        "email": "buyer@example.test",
        "name": "Buyer",
        "delivery_method": "standard",
        "payment_option": "A",
        "subtotal": subtotal,
        "coupon_discount": coupon_discount,
        "shipping_fee": shipping_fee,
        "total": subtotal - coupon_discount + shipping_fee,
    }
    values.update(kw)
    return Order.objects.create(**values)


def make_line(order: Order, variant: Variant, **kw) -> OrderLine:
    values = {
        "order": order,
        "variant": variant,
        "product_name_it": "Rosa",
        "sku": variant.sku,
        "qty": 2,
        "list_price": D("25.00"),
        "unit_price": D("25.00"),
    }
    values.update(kw)
    return OrderLine.objects.create(**values)


def make_payment(order: Order, **kw) -> Payment:
    values = {"order": order, "kind": "payment", "method": "cash", "amount": D("10.00")}
    values.update(kw)
    return Payment.objects.create(**values)
