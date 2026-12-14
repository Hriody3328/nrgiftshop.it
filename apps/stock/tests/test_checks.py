"""WP7 / M2: the default stock checks (one SQL statement each)."""

import pytest
from django.db import connection, transaction

from apps.stock import checks
from apps.stock.services.damaged import mark_damaged
from apps.stock.tests.purchase_helpers import receive

pytestmark = pytest.mark.django_db


class Rollback(Exception):
    pass


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def corrupted(statement: str, check, params: list | None = None) -> list[str]:
    """Corrupt inside a savepoint (the deferred invariant trigger never fires), run `check`,
    then roll the savepoint back."""
    out: list[str] = []
    try:
        with transaction.atomic():
            sql(statement, params)
            out = check()
            raise Rollback
    except Rollback:
        pass
    return out


def test_default_checks_are_registered():
    names = {fn.__name__ for fn in checks.registered_checks()}
    assert {
        "check_variant_counters",
        "check_lot_movements",
        "check_purchase_lots",
        "check_reservations",
    } <= names


def damage(owner, variant, qty):
    """Through the real service, so the ledger stays complete."""
    stock = variant.stock
    stock.refresh_from_db()
    return mark_damaged(
        actor=owner, variant_id=variant.pk, qty=qty, note="broken", expected_on_hand=stock.on_hand
    )[0]


def test_clean_data_has_no_problems(owner, variant, variant2, make_lot, shop_settings):
    make_lot(variant, 5)
    damage(owner, variant, 2)
    receive(owner, (variant2, 4, "3.00"))
    assert checks.run_checks() == []


def test_each_check_is_one_statement(django_assert_num_queries, variant, make_lot):
    make_lot(variant, 3)
    for fn in (
        checks.check_variant_counters,
        checks.check_lot_movements,
        checks.check_purchase_lots,
    ):
        with django_assert_num_queries(1):
            assert fn() == []


def test_counter_drift_is_reported_per_variant(variant, make_lot):
    make_lot(variant, 3)
    found = corrupted(
        "UPDATE stock_variantstock SET on_hand = on_hand + 1", checks.check_variant_counters
    )
    assert len(found) == 1 and f"Variant #{variant.pk}" in found[0]
    assert "on_hand 4 vs lots 3 vs movements 3" in found[0]


def test_damaged_counter_drift(owner, variant, make_lot, shop_settings):
    make_lot(variant, 3)
    damage(owner, variant, 1)
    found = corrupted(
        "UPDATE stock_variantstock SET damaged = damaged + 1", checks.check_variant_counters
    )
    assert len(found) == 1 and "damaged 2 vs damaged lots 1 vs movements 1" in found[0]


def test_lot_without_a_counter_row_is_drift(variant, make_lot):
    make_lot(variant, 3)
    found = corrupted("DELETE FROM stock_variantstock", checks.check_variant_counters)
    assert len(found) == 1 and "on_hand 0 vs lots 3" in found[0]


def test_lot_vs_movement_mismatch(variant, make_lot):
    lot = make_lot(variant, 3)
    # counters and lot move together (so even the trigger would pass); the ledger does not.
    found = corrupted(
        "UPDATE stock_stocklot SET qty_left = qty_left - 1 WHERE id = %s;"
        "UPDATE stock_variantstock SET on_hand = on_hand - 1",
        checks.check_lot_movements,
        [lot.pk],
    )
    assert found == [f"Lot #{lot.pk}: qty_left 2 vs movements 3"]


def test_damaged_lot_vs_movement_mismatch(owner, variant, make_lot, shop_settings):
    make_lot(variant, 3)
    dlot = damage(owner, variant, 2)
    found = corrupted(
        "UPDATE stock_damagedlot SET qty_left = 1 WHERE id = %s;"
        "UPDATE stock_variantstock SET damaged = 1",
        checks.check_lot_movements,
        [dlot.pk],
    )
    assert found == [f"Damaged lot #{dlot.pk}: qty_left 1 vs movements 2"]


@pytest.mark.parametrize("column", ["unit_cost", "qty", "voided_at"])
def test_purchase_lot_vs_line_mismatch(owner, variant, column):
    purchase = receive(owner, (variant, 3, "5.00"))
    line = purchase.lines.get()
    statement = {
        "unit_cost": "UPDATE stock_purchaseline SET unit_cost = 99 WHERE id = %s",
        "qty": "UPDATE stock_purchaseline SET qty = 7 WHERE id = %s",
        "voided_at": "UPDATE stock_purchaseline SET voided_at = now() WHERE id = %s",
    }[column]
    found = corrupted(statement, checks.check_purchase_lots, [line.pk])
    assert len(found) == 1 and f"Purchase line #{line.pk}" in found[0]


def test_purchase_date_and_vat_mismatch(owner, variant):
    purchase = receive(owner, (variant, 3, "5.00"))
    found = corrupted(
        "UPDATE stock_purchase SET rates_include_vat = NOT rates_include_vat WHERE id = %s",
        checks.check_purchase_lots,
        [purchase.pk],
    )
    assert len(found) == 1


def test_messages_carry_no_cost(owner, variant):
    purchase = receive(owner, (variant, 3, "5.55"))
    found = corrupted(
        "UPDATE stock_purchaseline SET unit_cost = 99.99 WHERE id = %s",
        checks.check_purchase_lots,
        [purchase.lines.get().pk],
    )
    assert "5.55" not in found[0] and "99.99" not in found[0]


def test_date_edit_after_a_line_was_removed_is_not_drift(owner, variant, variant2):
    from datetime import timedelta

    from django.utils import timezone

    from apps.stock.services.purchase_edit import LineEdit, update_purchase

    today = timezone.localdate()
    purchase = receive(owner, (variant, 2, "10.00"), (variant2, 3, "5.00"), date=today)
    keep, drop = purchase.lines.order_by("id")
    purchase.refresh_from_db()
    update_purchase(
        purchase.pk,
        actor=owner,
        loaded_at=purchase.updated_at,
        supplier_id=None,
        date=today,
        invoice_ref="",
        note="",
        lines=[
            LineEdit(keep.pk, variant.pk, 2, keep.unit_cost),
            LineEdit(drop.pk, variant2.pk, 3, drop.unit_cost, remove=True),
        ],
    )
    purchase.refresh_from_db()
    update_purchase(
        purchase.pk,
        actor=owner,
        loaded_at=purchase.updated_at,
        supplier_id=None,
        date=today - timedelta(days=3),
        invoice_ref="",
        note="",
        lines=[LineEdit(keep.pk, variant.pk, 2, keep.unit_cost)],
    )
    assert checks.check_purchase_lots() == []
    # real corruption of the live line is still reported
    found = corrupted(
        "UPDATE stock_purchaseline SET unit_cost = 99 WHERE id = %s",
        checks.check_purchase_lots,
        [keep.pk],
    )
    assert len(found) == 1 and f"Purchase line #{keep.pk}" in found[0]


def test_reservation_check_clean_and_drift(variant, owner):
    from apps.stock.tests.reservation_helpers import hold_stock

    receive(owner, (variant, 5, "10.00"))
    assert checks.check_reservations() == []
    hold_stock(variant, 2)
    assert checks.check_reservations() == []
    found = corrupted(
        "UPDATE stock_variantstock SET reserved = 3 WHERE variant_id = %s",
        checks.check_reservations,
        [variant.pk],
    )
    assert found == [f"Variant #{variant.pk}: reserved 3 vs active reservations 2"]
