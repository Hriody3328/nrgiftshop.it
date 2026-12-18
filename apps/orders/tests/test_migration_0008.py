"""plan-011 C1: migration 0008 forward and back on a database that already holds orders."""

from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction

from apps.orders.tests.factories import make_order


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def one(statement: str, params: list | None = None):
    with connection.cursor() as cur:
        cur.execute(statement, params or [])
        return cur.fetchone()


def refused(statement: str, params: list | None = None) -> None:
    with pytest.raises(DatabaseError), transaction.atomic():
        sql(statement, params)


@pytest.mark.django_db(transaction=True)
def test_round_trip_0008_0007_0008_with_orders_present():
    order = make_order()  # an existing order, coupon_discount = 0
    try:
        call_command("migrate", "orders", "0007", verbosity=0)
        assert one("SELECT 1 FROM pg_constraint WHERE conname = 'ord_coupon_needs_code'") is None
        # the 0006 body is back: coupon_code is not frozen, the money columns still are
        sql("UPDATE orders_order SET coupon_code = 'X' WHERE id = %s", [order.pk])
        sql("UPDATE orders_order SET coupon_code = '' WHERE id = %s", [order.pk])
        refused("UPDATE orders_order SET total = total + 1 WHERE id = %s", [order.pk])
    finally:
        # Every app: going below 0008 also unapplies apps that depend on it.
        call_command("migrate", verbosity=0)
    assert one("SELECT 1 FROM pg_constraint WHERE conname = 'ord_coupon_needs_code'") is not None
    refused("UPDATE orders_order SET coupon_code = 'X' WHERE id = %s", [order.pk])  # frozen again
    refused(
        "UPDATE orders_order SET coupon_discount = 1, total = total - 1 WHERE id = %s", [order.pk]
    )  # the money columns stay frozen
    assert one("SELECT coupon_discount FROM orders_order WHERE id = %s", [order.pk])[0] == Decimal(
        "0.00"
    )


@pytest.mark.django_db(transaction=True)
def test_the_0006_rules_survive_0008():
    """The email placeholder and user_id rules of 0006 are kept exactly."""
    order = make_order()
    refused("UPDATE orders_order SET email = 'other@example.test' WHERE id = %s", [order.pk])
    refused("UPDATE orders_order SET payment_option = 'B' WHERE id = %s", [order.pk])
