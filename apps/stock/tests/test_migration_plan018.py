"""plan-018: migration 0006 numbers the purchases that exist before it, in id order, with the Rome
year, marks them untracked, moves the sequence past them and is reversible."""

import re
import uuid
from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.stock.models import Purchase
from apps.stock.tests.purchase_helpers import receive

BEFORE = [("stock", "0005_reservation_guards")]

# 23:30 on 31 Dec in Rome (UTC+1) is 22:30 UTC, still 31 Dec; 00:30 on 1 Jan Rome is 23:30 UTC on
# 31 Dec, so the UTC year (2026) differs from the Rome year (2027).
ROME_NEW_YEAR = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)  # 2027-01-01 00:30 in Rome
ROME_LATE_EVENING = datetime(2026, 12, 31, 22, 30, tzinfo=UTC)  # 2026-12-31 23:30 in Rome
MID_YEAR = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def _migrate(targets) -> MigrationExecutor:
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return executor


def _latest():
    return MigrationExecutor(connection).loader.graph.leaf_nodes()


def _insert_old(created_at: datetime) -> int:
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO stock_purchase (date, invoice_ref, note, rates_include_vat, entry_key,"
            " created_at, updated_at, void_reason) VALUES (%s, '', '', true, %s, %s, %s, '')"
            " RETURNING id",
            [created_at.date(), uuid.uuid4(), created_at, created_at],
        )
        return cur.fetchone()[0]


@pytest.mark.django_db(transaction=True)
def test_plan018_numbers_old_purchases_in_id_order_with_rome_year(shop_settings, owner, variant):
    try:
        _migrate(BEFORE)
        ids = [
            _insert_old(MID_YEAR),
            _insert_old(ROME_LATE_EVENING),
            _insert_old(ROME_NEW_YEAR),
        ]
        _migrate(_latest())
        rows = list(Purchase.objects.filter(pk__in=ids).order_by("id"))
        assert [r.number for r in rows] == [
            "ACQ-2026-000001",
            "ACQ-2026-000002",
            "ACQ-2027-000003",  # Rome is already in the new year
        ]
        assert {r.pay_state for r in rows} == {"untracked"}
        assert all(r.bill_total is None for r in rows)

        new = receive(owner, (variant, 1, "2.00"))
        assert re.fullmatch(r"ACQ-\d{4}-000004", new.number)
        assert new.pay_state == "unpaid"

        # Back and forward again, with the rows still there.
        _migrate(BEFORE)
        _migrate(_latest())
        again = list(Purchase.objects.filter(pk__in=[*ids, new.pk]).order_by("id"))
        assert [r.number[-6:] for r in again] == ["000001", "000002", "000003", "000004"]
    finally:
        _migrate(_latest())


@pytest.mark.django_db(transaction=True)
def test_plan018_migrates_an_empty_purchase_table(shop_settings, owner, variant):
    try:
        _migrate(BEFORE)
        with connection.cursor() as cur:
            cur.execute("DELETE FROM stock_purchase")  # a clean table at 0005
        _migrate(_latest())  # setval guard: no "value 0 is out of bounds"
        first = receive(owner, (variant, 1, "2.00"))
        assert first.number.endswith("-000001")
    finally:
        _migrate(_latest())
