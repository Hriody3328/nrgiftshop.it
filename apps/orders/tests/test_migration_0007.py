"""T15: migration 0007 forward and back, the CHECK, the frozen trigger, `MoneyFormKey`."""

import uuid

import pytest
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from apps.orders.models import MoneyFormKey
from apps.orders.tests.factories import make_order

NEW_INDEXES = ("ord_review", "ord_cancel_open", "ord_open_delivery", "ord_delivered_at")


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


def set_cols(order, closed_at, outcome) -> None:
    sql(
        "UPDATE orders_order SET cancel_request_closed_at = %s, cancel_request_outcome = %s"
        " WHERE id = %s",
        [closed_at, outcome, order.pk],
    )


@pytest.mark.django_db
def test_check_accepts_and_refuses_the_right_rows():
    now = timezone.now()
    order = make_order(cancel_requested_at=now)
    set_cols(order, now, "approved")
    set_cols(order, now, "declined")
    set_cols(order, None, "")
    refused(
        "UPDATE orders_order SET cancel_request_outcome = 'approved' WHERE id = %s", [order.pk]
    )  # outcome without a closing time
    refused(
        "UPDATE orders_order SET cancel_request_closed_at = now() WHERE id = %s", [order.pk]
    )  # closing time without an outcome
    refused(
        "UPDATE orders_order SET cancel_request_closed_at = now(),"
        " cancel_request_outcome = 'maybe' WHERE id = %s",
        [order.pk],
    )
    never_asked = make_order()
    refused(
        "UPDATE orders_order SET cancel_request_closed_at = now(),"
        " cancel_request_outcome = 'approved' WHERE id = %s",
        [never_asked.pk],
    )  # closed although never requested


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["new", "confirmed"])
def test_frozen_trigger_allows_the_new_columns_on_new_and_confirmed(status):
    now = timezone.now()
    order = make_order(status=status, cancel_requested_at=now)
    set_cols(order, now, "declined")
    order.refresh_from_db()
    assert order.cancel_request_outcome == "declined"
    refused("UPDATE orders_order SET total = total + 1 WHERE id = %s", [order.pk])  # still frozen


@pytest.mark.django_db
def test_money_form_key_primary_key_refuses_a_duplicate_and_is_append_only():
    order = make_order()
    key = uuid.uuid4()
    MoneyFormKey.objects.create(key=key, order=order, action="credit")
    with pytest.raises(IntegrityError), transaction.atomic():
        MoneyFormKey.objects.create(key=key, order=order, action="reverse")
    refused("UPDATE orders_moneyformkey SET action = 'reverse' WHERE key = %s", [str(key)])
    refused("DELETE FROM orders_moneyformkey WHERE key = %s", [str(key)])
    assert MoneyFormKey.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_round_trip_0007_0006_0007():
    try:
        call_command("migrate", "orders", "0006", verbosity=0)
        assert one("SELECT to_regclass('orders_moneyformkey')")[0] is None
        for name in NEW_INDEXES:
            assert one("SELECT 1 FROM pg_indexes WHERE indexname = %s", [name]) is None
        assert (
            one(
                "SELECT 1 FROM information_schema.columns WHERE table_name = 'orders_order'"
                " AND column_name = 'cancel_request_outcome'"
            )
            is None
        )
    finally:
        # Every app: going below 0007 also unapplies apps that depend on it (fulfilment).
        call_command("migrate", verbosity=0)
    assert one("SELECT to_regclass('orders_moneyformkey')")[0] is not None
    for name in NEW_INDEXES:
        assert one("SELECT 1 FROM pg_indexes WHERE indexname = %s", [name]) is not None
    assert one("SELECT 1 FROM pg_constraint WHERE conname = 'ord_cancel_req_outcome'") is not None
