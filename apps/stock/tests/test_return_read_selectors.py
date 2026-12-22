"""plan-021 R3: the purchase-page and supplier-page read selectors for returns."""

from datetime import timedelta
from decimal import Decimal

import pytest

from apps.stock.models import SupplierCredit
from apps.stock.selectors import purchases as psel
from apps.stock.selectors import supplier_payments as sel
from apps.stock.services.returns import void_return

from .purchase_helpers import today
from .return_helpers import buy, item, make_return

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def test_returned_qty_by_line_counts_live_returns_only(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=6)
    line_id = lot.purchase_line_id
    assert psel.returned_qty_by_line(p.pk) == {}
    first = make_return(owner, supplier, item(lot, 2))
    make_return(owner, supplier, item(lot, 1))
    assert psel.returned_qty_by_line(p.pk) == {line_id: 3}
    void_return(first.pk, actor=owner, reason="wrong one")
    assert psel.returned_qty_by_line(p.pk) == {line_id: 1}


def test_returned_qty_by_line_is_scoped_to_the_purchase(owner, supplier, variant):
    p1, _lot1 = buy(owner, supplier, variant, qty=4)
    p2, lot2 = buy(owner, supplier, variant, qty=4)
    make_return(owner, supplier, item(lot2, 2))
    assert psel.returned_qty_by_line(p1.pk) == {}
    assert psel.returned_qty_by_line(p2.pk) == {lot2.purchase_line_id: 2}


def test_returned_qty_has_no_money_and_one_query(
    owner, supplier, variant, django_assert_num_queries
):
    p, lot = buy(owner, supplier, variant, qty=4)
    make_return(owner, supplier, item(lot, 2))
    with django_assert_num_queries(1):
        psel.returned_qty_by_line(p.pk)


def test_purchase_returns_with_cost_lists_live_first(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=9, date=today() - timedelta(days=5))
    old = make_return(owner, supplier, item(lot, 2), date=today() - timedelta(days=3))
    new = make_return(owner, supplier, item(lot, 3), date=today() - timedelta(days=1))
    void_return(new.pk, actor=owner, reason="not sent")
    third = make_return(owner, supplier, item(lot, 1), date=today() - timedelta(days=2))
    rows = psel.purchase_returns_with_cost(p.pk)
    assert [(r["return_id"], r["number"], r["qty"], r["voided"]) for r in rows] == [
        (third.pk, third.number, 1, False),
        (old.pk, old.number, 2, False),
        (new.pk, new.number, 3, True),
    ]
    assert rows[0]["date"] == today() - timedelta(days=2)


def test_purchase_returns_with_cost_sums_lines_of_one_return(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=9)
    ret = make_return(owner, supplier, item(lot, 4))
    assert [(r["return_id"], r["qty"]) for r in psel.purchase_returns_with_cost(p.pk)] == [
        (ret.pk, 4)
    ]
    other, _ = buy(owner, supplier, variant, qty=2)
    assert psel.purchase_returns_with_cost(other.pk) == []


def test_legacy_credit_notes_are_listed_newest_first(owner, supplier):
    assert sel.legacy_credit_notes_with_cost(supplier.pk) == []
    a = SupplierCredit.objects.create(
        supplier=supplier, amount=D("5.00"), note="old", created_by=owner
    )
    b = SupplierCredit.objects.create(supplier=supplier, amount=D("7.00"), note="newer")
    rows = sel.legacy_credit_notes_with_cost(supplier.pk)
    assert [r["id"] for r in rows] == [b.pk, a.pk]
    assert rows[1]["amount"] == D("5.00") and rows[1]["note"] == "old"
    assert rows[1]["author"]
