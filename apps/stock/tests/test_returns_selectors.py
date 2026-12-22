"""plan-021 R3: the purchase-return selectors (lot picker, list, detail, history)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.stock.models import Supplier
from apps.stock.selectors import returns as sel
from apps.stock.services.adjustments import adjust_stock
from apps.stock.services.purchases import void_purchase
from apps.stock.services.returns import void_return

from .purchase_helpers import receive
from .reservation_helpers import hold_stock
from .return_helpers import buy, item, make_return

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _lot_ids(rows) -> list[int]:
    return [r["lot_id"] for r in rows]


# ---- the lot picker -----------------------------------------------------------------------------


def test_picker_lists_only_this_suppliers_live_lots_with_units(owner, supplier, variant):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    _, mine = buy(owner, supplier, variant, qty=5, cost="4.00")
    buy(owner, other, variant, qty=3, cost="9.00")
    rows = list(sel.returnable_lots_with_cost(supplier.pk))
    assert _lot_ids(rows) == [mine.pk]
    row = rows[0]
    assert (row["bought"], row["qty_left"], row["unit_cost"], row["free"]) == (5, 5, D("4.00"), 5)
    assert row["cost_includes_vat"] is True
    assert row["purchase_number"].startswith("ACQ-") and row["variant_free"] == 8


def test_picker_leaves_out_empty_voided_and_adjustment_lots(owner, supplier, variant):
    emptied, lot_a = buy(owner, supplier, variant, qty=2)
    voided, lot_b = buy(owner, supplier, variant, qty=2)
    _, lot_c = buy(owner, supplier, variant, qty=4)
    make_return(owner, supplier, item(lot_a, 2))  # lot A is empty now
    void_purchase(voided.pk, actor=owner, loaded_at=voided.updated_at, reason="entered by mistake")
    adjust_stock(
        actor=owner,
        variant_id=variant.pk,
        mode="add",
        expected_on_hand=variant.stock.on_hand,
        note="found",
        qty=3,
        unit_cost=D("1.00"),
    )
    assert emptied and lot_b
    assert _lot_ids(sel.returnable_lots_with_cost(supplier.pk)) == [lot_c.pk]


def test_picker_free_units_follow_the_reserved_formula(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    _, lot2 = buy(owner, supplier, variant, qty=5)
    hold_stock(variant, 7)  # 10 on hand - 7 reserved = 3 free for the product
    rows = {r["lot_id"]: r for r in sel.returnable_lots_with_cost(supplier.pk)}
    assert rows[lot.pk]["variant_free"] == 3 and rows[lot.pk]["free"] == 3
    assert rows[lot2.pk]["free"] == 3
    hold_stock(variant, 3)  # nothing free: the product leaves the picker
    assert list(sel.returnable_lots_with_cost(supplier.pk)) == []
    assert sel.return_lot_with_cost(lot.pk, supplier.pk) is None


def test_picker_search_matches_name_sku_and_the_purchase_number(
    owner, supplier, variant, make_product
):
    rose = variant
    tulip = make_product("Tulipano").variants.get()
    p1, l1 = buy(owner, supplier, rose, qty=2)
    p2, l2 = buy(owner, supplier, tulip, qty=2)
    assert _lot_ids(sel.returnable_lots_with_cost(supplier.pk, "tulip")) == [l2.pk]
    assert _lot_ids(sel.returnable_lots_with_cost(supplier.pk, rose.sku)) == [l1.pk]
    assert _lot_ids(sel.returnable_lots_with_cost(supplier.pk, p1.number)) == [l1.pk]
    assert p2 and _lot_ids(sel.returnable_lots_with_cost(supplier.pk, "nothing-here")) == []


def test_picker_is_one_query_and_honours_the_limit(
    owner, supplier, variant, django_assert_num_queries
):
    for _ in range(3):
        buy(owner, supplier, variant, qty=1)
    with django_assert_num_queries(1):
        assert len(list(sel.returnable_lots_with_cost(supplier.pk))) == 3
    assert len(list(sel.returnable_lots_with_cost(supplier.pk, limit=2))) == 2


def test_one_lot_for_the_form_line_is_refused_for_the_wrong_supplier(owner, supplier, variant):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    _, lot = buy(owner, supplier, variant, qty=5)
    assert sel.return_lot_with_cost(lot.pk, supplier.pk)["lot_id"] == lot.pk
    assert sel.return_lot_with_cost(lot.pk, other.pk) is None
    assert sel.return_lot_with_cost(999999, supplier.pk) is None


def test_return_suppliers_have_stock_to_take_back(owner, supplier, variant):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    assert list(sel.return_suppliers()) == []
    _, lot = buy(owner, supplier, variant, qty=2)
    assert [s["name"] for s in sel.return_suppliers()] == ["Fiorita Srl"]
    make_return(owner, supplier, item(lot, 2))
    assert other and list(sel.return_suppliers()) == []


# ---- list ---------------------------------------------------------------------------------------


def test_list_counts_lines_and_pieces_in_one_query(
    owner, supplier, variant, make_product, django_assert_num_queries
):
    tulip = make_product("Tulipano").variants.get()
    _, a = buy(owner, supplier, variant, qty=5)
    _, b = buy(owner, supplier, tulip, qty=4)
    ret = make_return(owner, supplier, item(a, 2), item(b, 3), credit_ref="CN-1")
    with django_assert_num_queries(1):
        (row,) = list(sel.return_list_with_cost())
    assert (row["id"], row["line_count"], row["pcs"]) == (ret.pk, 2, 5)
    assert row["supplier_name"] == "Fiorita Srl" and row["credit_total"] == ret.credit_total
    assert row["author"] and row["voided_at"] is None


def test_list_filters(owner, supplier, variant, make_product):
    other = Supplier.objects.create(name="Altro Srl", created_by=owner)
    tulip = make_product("Tulipano").variants.get()
    _, a = buy(owner, supplier, variant, qty=5)
    _, b = buy(owner, other, tulip, qty=5, date=timezone.localdate() - timedelta(days=3))
    first = make_return(owner, supplier, item(a, 1), credit_ref="CN-AAA")
    second = make_return(owner, other, item(b, 1), date=timezone.localdate() - timedelta(days=1))
    void_return(second.pk, actor=owner, reason="entered twice")

    def ids(*args, **kw):
        return [r["id"] for r in sel.return_list_with_cost(*args, **kw)]

    assert ids() == [first.pk, second.pk]  # newest date first
    assert ids(supplier_id=other.pk) == [second.pk]
    assert ids(voided=True) == [second.pk] and ids(voided=False) == [first.pk]
    assert ids(first.number) == [first.pk] and ids("CN-AAA") == [first.pk]
    assert ids("altro") == [second.pk] and ids("tulip") == [second.pk]
    assert ids(variant.sku) == [first.pk] and ids("zzz") == []


# ---- detail and history -------------------------------------------------------------------------


def test_detail_shows_lines_and_where_the_credit_went(
    owner, supplier, variant, django_assert_num_queries
):
    p1, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 3))  # credit 12.00
    # a new purchase uses the credit
    new = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk, entry_key=uuid.uuid4())
    with django_assert_num_queries(3):
        detail = sel.return_detail_with_cost(ret.pk)
    assert detail["number"] == ret.number and detail["qty"] == 3
    (line,) = detail["lines"]
    assert (line["purchase_number"], line["qty"], line["unit_cost"], line["line_total"]) == (
        p1.number,
        3,
        D("4.00"),
        D("12.00"),
    )
    assert detail["lines_total"] == D("12.00") and detail["credit_total"] == D("12.00")
    (alloc,) = detail["allocations"]
    assert (alloc["number"], alloc["amount"]) == (new.number, D("10.00"))
    assert detail["credit_now"] == D("2.00")
    assert sel.return_detail_with_cost(999999) is None


def test_detail_of_a_voided_return_has_no_credit_left(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    ret = make_return(owner, supplier, item(lot, 2))
    void_return(ret.pk, actor=owner, reason="wrong lot")
    detail = sel.return_detail_with_cost(ret.pk)
    assert detail["voided_at"] and detail["void_reason"] == "wrong lot"
    assert detail["credit_now"] == D("0.00") and detail["allocations"] == []
    assert detail["voided_by_name"]


def test_detail_allocations_are_what_a_void_reopens(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))
    new = receive(owner, (variant, 1, "6.00"), supplier_id=supplier.pk, entry_key=uuid.uuid4())
    (row,) = sel.return_detail_with_cost(ret.pk)["allocations"]
    assert (row["number"], row["amount"]) == (new.number, D("6.00"))


def test_history_lists_the_log_rows_oldest_first(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    ret = make_return(owner, supplier, item(lot, 1))
    void_return(ret.pk, actor=owner, reason="by mistake")
    actions = [h["action"] for h in sel.return_history(ret.pk)]
    assert actions == ["stock.return_created", "stock.return_voided"]
    assert all(h["actor_name"] for h in sel.return_history(ret.pk))
    assert list(sel.return_history(999999)) == []


def test_return_suppliers_need_free_units(owner, supplier, variant):
    from apps.stock.tests.reservation_helpers import hold_stock

    buy(owner, supplier, variant, qty=3)
    assert [s["id"] for s in sel.return_suppliers()] == [supplier.pk]
    hold_stock(variant, 3)
    assert list(sel.return_suppliers()) == []


def test_picker_orders_by_the_shown_name_and_can_tell_it_was_cut(owner, supplier, variant):
    for _ in range(3):
        buy(owner, supplier, variant, qty=1)
    assert len(list(sel.returnable_lots_with_cost(supplier.pk, "", 2))) == 2
    assert len(list(sel.returnable_lots_with_cost(supplier.pk, "", 4))) == 3


def test_filter_suppliers_keep_the_chosen_and_those_with_returns(owner, supplier, variant):
    from apps.stock.models import Supplier

    gone = Supplier.objects.create(name="Gone Srl", active=False, created_by=owner)
    assert gone.pk not in [s["id"] for s in sel.return_filter_suppliers(None)]
    assert gone.pk in [s["id"] for s in sel.return_filter_suppliers(gone.pk)]
    _, lot = buy(owner, supplier, variant, qty=2)
    supplier.active = False
    supplier.save()
    make_return(owner, supplier, item(lot, 1))
    assert supplier.pk in [s["id"] for s in sel.return_filter_suppliers(None)]
