import uuid
from datetime import date
from decimal import Decimal

import pytest

from apps.stock.models import MovementKind, StockMovement, SupplierCredit
from apps.stock.selectors import alerts, stock
from apps.stock.selectors.adjustments import (
    _ADJUSTMENT,
    adjustment_list,
    at_risk_total,
    damaged_list,
    damaged_list_with_cost,
)
from apps.stock.services.adjustments import adjust_stock
from apps.stock.services.damaged import mark_damaged, write_off

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal
SECRET_NOTE = "customer Mario Rossi"


def test_alerts_reexports_the_stock_selectors_not_copies():
    assert alerts.low_stock is stock.low_stock
    assert alerts.low_stock_count is stock.low_stock_count
    assert alerts.LowRow is stock.LowRow


def test_low_stock_through_alerts(variant, make_lot):
    assert alerts.low_stock_count() == 0  # never stocked
    make_lot(variant, 3)
    assert alerts.low_stock_count() == 0  # threshold 0 (default): sold out only
    from apps.catalogue.models import Product, Variant

    Product.objects.filter(pk=variant.product_id).update(active=True)
    Variant.objects.filter(pk=variant.pk).update(low_stock_threshold=3)
    assert alerts.low_stock_count() == 1
    row = alerts.low_stock()[0]
    assert (row.variant_id, row.available, row.threshold, row.state) == (variant.pk, 3, 3, "low")


def _remove(owner, v, qty, expected, **kw):
    return adjust_stock(
        actor=owner,
        variant_id=v.pk,
        mode="remove",
        qty=qty,
        reason="gift",
        expected_on_hand=expected,
        note=kw.get("note", "gift to a friend"),
    )


def test_adjustment_list_groups_movements_by_batch_newest_first(owner, variant, make_lot, supplier):
    make_lot(variant, 3, "10.00", date(2026, 1, 1), supplier=supplier)
    make_lot(variant, 4, "12.00", date(2026, 2, 1), supplier=supplier)
    first = _remove(owner, variant, 5, 7, note=SECRET_NOTE)  # spans two lots: two movements
    second = adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="add",
        qty=4,
        unit_cost=D("1.00"),
        expected_on_hand=2,
        note="found a box",
    )
    rows = list(adjustment_list())
    assert [(r["batch"], r["qty"], r["kind"]) for r in rows] == [
        (second, 4, "adjust_in"),
        (first, -5, "adjust_out"),
    ]
    assert rows[1]["note"] == SECRET_NOTE and rows[1]["reason"] == "gift"
    assert rows[0]["sku"] == variant.sku and rows[0]["name_it"] == "Rosa"
    assert rows[0]["user_name"] == owner.email


def _old_supplier_return(variant, supplier, **fk):
    """A row the removed "return to supplier" flows used to write: always carries a credit."""
    credit = SupplierCredit.objects.create(supplier=supplier, amount=D("1.00"))
    return StockMovement.objects.create(
        variant=variant,
        kind=MovementKind.SUPPLIER_RETURN,
        batch=uuid.uuid4(),
        supplier_credit=credit,
        reason="supplier",
        note="wrong colour",
        **fk,
    )


def test_adjustment_list_shows_old_supplier_returns_but_not_damaged_actions(
    owner, variant, make_lot, make_damaged, supplier
):
    lot = make_lot(variant, 5, "10.00", supplier=supplier)
    _old_supplier_return(variant, supplier, on_hand_delta=-1, damaged_delta=0, lot=lot)
    dlot = make_damaged(lot, 2)
    # an old "damaged to supplier" row has a credit but takes from the damaged lot: not listed
    _old_supplier_return(variant, supplier, on_hand_delta=0, damaged_delta=-1, damaged_lot=dlot)
    d = mark_damaged(actor=owner, variant_id=variant.pk, qty=1, expected_on_hand=3, note="cracked")
    write_off(d[0].pk, actor=owner, qty=1, expected_qty_left=1, note="trash")
    kinds = sorted(r["kind"] for r in adjustment_list())
    assert kinds == ["supplier_return"]


def test_adjustment_list_filter_requires_a_supplier_credit():
    """The filter itself: a supplier_return counts as an adjustment only with a credit set (the
    DB shape already forbids a credit-less one, so the Q is checked, not a row)."""
    assert "supplier_credit" in str(_ADJUSTMENT)


def test_adjustment_list_query_count_is_fixed(
    owner, variant, make_lot, django_assert_max_num_queries
):
    make_lot(variant, 20)
    for i in range(4):
        _remove(owner, variant, 1, 20 - i)
    with django_assert_max_num_queries(1):
        assert len(list(adjustment_list())) == 4


def test_public_damaged_list_has_no_cost_and_no_note(owner, variant, make_lot):
    make_lot(variant, 5, "12.34")
    mark_damaged(actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=5, note=SECRET_NOTE)
    qs = damaged_list()
    sql = str(qs.query).lower()
    assert "unit_cost" not in sql and '"note"' not in sql and "cost_includes_vat" not in sql
    (row,) = list(qs)
    assert isinstance(row, dict)
    assert row["qty_left"] == 2 and row["qty_in"] == 2 and row["sku"] == variant.sku
    assert not {"unit_cost", "at_risk", "note", "cost_includes_vat"} & set(row)
    assert "12.34" not in str(row) and "Mario" not in str(row)


def test_owner_damaged_list_has_cost_at_risk_and_skips_empty_lots(owner, variant, make_lot):
    make_lot(variant, 6, "12.34")
    keep = mark_damaged(
        actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=6, note="cracked"
    )
    gone = mark_damaged(
        actor=owner, variant_id=variant.pk, qty=1, expected_on_hand=4, note="chipped"
    )
    write_off(gone[0].pk, actor=owner, qty=1, expected_qty_left=1, note="trash")
    rows = list(damaged_list_with_cost())
    assert len(rows) == 1 and len(list(damaged_list())) == 1
    assert rows[0]["id"] == keep[0].pk and rows[0]["unit_cost"] == D("12.34")
    assert rows[0]["at_risk"] == D("24.68")


def test_at_risk_total_sums_open_lots_and_is_zero_when_empty(owner, variant, variant2, make_lot):
    assert at_risk_total() == D("0.00")
    make_lot(variant, 5, "10.00")
    make_lot(variant2, 5, "3.50")
    mark_damaged(actor=owner, variant_id=variant.pk, qty=2, expected_on_hand=5, note="cracked")
    d2 = mark_damaged(actor=owner, variant_id=variant2.pk, qty=3, expected_on_hand=5, note="wet")
    assert at_risk_total() == D("30.50")
    write_off(d2[0].pk, actor=owner, qty=3, expected_qty_left=3, note="trash")
    assert at_risk_total() == D("20.00")


def test_damaged_list_orders_newest_first_with_a_fixed_query_count(
    owner, variant, make_lot, django_assert_max_num_queries
):
    make_lot(variant, 10)
    made = [
        mark_damaged(
            actor=owner, variant_id=variant.pk, qty=1, expected_on_hand=10 - i, note="cracked"
        )[0]
        for i in range(3)
    ]
    with django_assert_max_num_queries(1):
        ids = [r["id"] for r in damaged_list()]
    assert ids == [d.pk for d in reversed(made)]
