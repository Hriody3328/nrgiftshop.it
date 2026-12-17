"""Migration 0006 guards (plan-007 §6, R9; T34, T34b): linked orders never move, the contact email
changes only to the erasure placeholder on a finished order, the My orders index, and the
0006 -> 0005 -> 0006 round trip."""

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction

from apps.orders.tests.factories import make_order
from apps.orders.tests.svc import make_customer

D_PLACEHOLDER = "erased-{}@erased.invalid"


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def refused(statement: str, params: list | None = None) -> None:
    with pytest.raises(DatabaseError), transaction.atomic():
        sql(statement, params)


def set_email(order, value) -> None:
    sql("UPDATE orders_order SET email = %s WHERE id = %s", [value, order.pk])


@pytest.mark.django_db
def test_user_goes_null_to_account_but_never_account_to_account():
    a, b = make_customer(), make_customer()
    order = make_order()
    sql("UPDATE orders_order SET user_id = %s WHERE id = %s", [a.pk, order.pk])  # NULL -> X
    sql("UPDATE orders_order SET user_id = %s WHERE id = %s", [a.pk, order.pk])  # unchanged
    refused("UPDATE orders_order SET user_id = %s WHERE id = %s", [b.pk, order.pk])  # X -> Y
    refused("UPDATE orders_order SET user_id = NULL WHERE id = %s", [order.pk])  # X -> NULL


@pytest.mark.django_db
def test_email_is_frozen_except_the_placeholder_on_a_finished_order():
    new = make_order()
    refused("UPDATE orders_order SET email = 'other@example.test' WHERE id = %s", [new.pk])
    # the placeholder on an order that is still New is refused
    refused("UPDATE orders_order SET email = %s WHERE id = %s", [D_PLACEHOLDER.format(1), new.pk])
    done = make_order(status="delivered")
    refused("UPDATE orders_order SET email = 'other@example.test' WHERE id = %s", [done.pk])
    refused(
        "UPDATE orders_order SET email = %s WHERE id = %s", ["erased-x@erased.invalid", done.pk]
    )
    refused(
        "UPDATE orders_order SET email = %s WHERE id = %s", ["erased-1@erased.example", done.pk]
    )
    set_email(done, D_PLACEHOLDER.format(done.pk))  # allowed
    done.refresh_from_db()
    assert done.email == D_PLACEHOLDER.format(done.pk)


@pytest.mark.django_db
def test_placeholder_needs_an_unchanged_status():
    order = make_order(status="delivered")
    refused(
        "UPDATE orders_order SET email = %s, status = 'returned' WHERE id = %s",
        [D_PLACEHOLDER.format(order.pk), order.pk],
    )


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["delivered", "cancelled", "returned"])
def test_a_final_orders_email_cannot_be_blanked(status):  # T34b (R9)
    order = make_order(status=status)
    refused("UPDATE orders_order SET email = NULL WHERE id = %s", [order.pk])
    refused("UPDATE orders_order SET email = '' WHERE id = %s", [order.pk])


@pytest.mark.django_db
def test_a_store_order_with_no_email_cannot_get_the_placeholder():  # T34b (R9)
    store = make_order(
        channel="store", email=None, status="delivered", delivery_method=None, payment_option=None
    )
    refused("UPDATE orders_order SET email = %s WHERE id = %s", [D_PLACEHOLDER.format(1), store.pk])
    sql("UPDATE orders_order SET name = 'x' WHERE id = %s", [store.pk])  # other columns still ok


@pytest.mark.django_db
def test_my_orders_index_exists():
    with connection.cursor() as cur:
        cur.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'ord_user_created'")
        (definition,) = cur.fetchone()
    assert "user_id" in definition and "created_at DESC" in definition
    assert "WHERE (user_id IS NOT NULL)" in definition


@pytest.mark.django_db(transaction=True)
def test_round_trip_0006_0005_0006_restores_the_0003_behaviour():  # T34
    # Rows are made through the ORM before migrating down: the model has columns
    # (0007+) that do not exist at 0005, so the ORM cannot insert there.
    a, b = make_customer(), make_customer()
    order = make_order(status="delivered")
    try:
        call_command("migrate", "orders", "0005", verbosity=0)
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_indexes WHERE indexname = 'ord_user_created'")
            assert cur.fetchone() is None
        # 0003 body: email frozen for everyone, the placeholder included ...
        refused(
            "UPDATE orders_order SET email = %s WHERE id = %s", [D_PLACEHOLDER.format(1), order.pk]
        )
        # ... and the account is not frozen (plan-007 links with the 0006 rule)
        sql("UPDATE orders_order SET user_id = %s WHERE id = %s", [a.pk, order.pk])
        sql("UPDATE orders_order SET user_id = %s WHERE id = %s", [b.pk, order.pk])
        refused("UPDATE orders_order SET total = total + 1 WHERE id = %s", [order.pk])
    finally:
        # Every app: going below 0007 also unapplies apps that depend on it (fulfilment).
        call_command("migrate", verbosity=0)
    other = make_order(status="delivered")
    set_email(other, D_PLACEHOLDER.format(other.pk))
    mine = make_order()
    sql("UPDATE orders_order SET user_id = %s WHERE id = %s", [a.pk, mine.pk])
    refused("UPDATE orders_order SET user_id = %s WHERE id = %s", [b.pk, mine.pk])
