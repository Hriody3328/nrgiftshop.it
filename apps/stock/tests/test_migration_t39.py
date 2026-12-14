"""T39 (L9): the plan-005 stock migrations run on a database that already holds stock rows,
and the new guards work afterwards."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.stock.models import StockLot, StockReservation, VariantStock
from apps.stock.services.locks import lock_stock
from apps.stock.tests.reservation_helpers import _order_line

BEFORE = [("stock", "0003_backfill_variant_stock")]


def _migrate(targets: list[tuple[str, str]]) -> MigrationExecutor:
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return executor


def _latest() -> list[tuple[str, str]]:
    return MigrationExecutor(connection).loader.graph.leaf_nodes()


@pytest.mark.django_db(transaction=True)
def test_plan005_stock_migrations_apply_over_existing_stock_rows(make_product):
    variant = make_product("Rosa").variants.get()
    try:
        # Go back to the plan-004 state, then put stock rows in it (one counter + one lot).
        _migrate(BEFORE)
        with transaction.atomic():
            stock = lock_stock([variant.pk])[variant.pk]
            assert stock.reserved == 0
            StockLot.objects.create(
                variant=variant,
                source="adjustment",
                received_on="2026-01-01",
                qty_in=4,
                qty_left=4,
                unit_cost="10.00",
                cost_includes_vat=True,
            )
            VariantStock.objects.filter(pk=variant.pk).update(on_hand=4)
        assert StockLot.objects.filter(variant=variant).count() == 1

        # Forward over those rows: no "pending trigger events" error, data untouched.
        _migrate(_latest())
        stock = VariantStock.objects.get(pk=variant.pk)
        assert (stock.on_hand, stock.reserved) == (4, 0)
        assert StockLot.objects.filter(variant=variant, qty_left=4).exists()

        # The upgraded invariant is live: a reservation needs its counter in the same commit.
        line = _order_line(variant, 2)
        with pytest.raises(IntegrityError), transaction.atomic():
            StockReservation.objects.create(order_line=line, variant=variant, qty=2)
            with connection.cursor() as cur:
                cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        with transaction.atomic():
            StockReservation.objects.create(order_line=line, variant=variant, qty=2)
            VariantStock.objects.filter(pk=variant.pk).update(reserved=2)
        assert VariantStock.objects.get(pk=variant.pk).reserved == 2
    finally:
        with connection.cursor() as cur:
            cur.execute("SET CONSTRAINTS ALL DEFERRED")
        _migrate(_latest())


@pytest.mark.django_db(transaction=True)
def test_migrations_are_reversible_and_repeatable():
    _migrate(BEFORE)
    _migrate(_latest())
    with connection.cursor() as cur:
        cur.execute("SELECT to_regclass('stock_stockreservation') IS NOT NULL")
        assert cur.fetchone()[0] is True
