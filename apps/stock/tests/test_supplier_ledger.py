"""plan-020 B: the supplier ledger selector (order, running balance, paging, voids, identity)."""

import uuid
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.stock.models import PayState, Purchase, PurchasePayment, Supplier
from apps.stock.selectors import supplier_ledger as led
from apps.stock.selectors import supplier_payments as sel
from apps.stock.selectors.purchases import with_money
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchase_payments import add_payment, void_payment
from apps.stock.services.purchases import void_purchase
from apps.stock.services.refunds import void_refund
from apps.stock.services.returns import void_return
from apps.stock.services.supplier_payments import Allocation, pay_supplier, void_supplier_payment

from .purchase_helpers import edit_kwargs, post_lines, receive, today
from .return_helpers import buy, item, make_return, refund

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _buy(owner, supplier, variant, total="10.00", days_ago=0, **kw):
    """A purchase of one unit at `total`."""
    return receive(
        owner,
        (variant, 1, total),
        supplier_id=supplier.pk,
        date=today() - timedelta(days=days_ago),
        **kw,
    )


def _single(owner, p, amount, days_ago=0, method="cash", reference=""):
    pay, _ = add_payment(
        p.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=today() - timedelta(days=days_ago),
        method=method,
        amount=D(amount),
        reference=reference,
    )
    return pay


def _due(p) -> Decimal:
    row = next(r for r in sel.due_purchases_with_cost(p.supplier_id).rows if r["id"] == p.pk)
    return row["due"]


def _spread(owner, supplier, amount, parts=(), days_ago=0, reference=""):
    """Pay the supplier `amount`; `parts` = [(purchase, amount)]. The rest is credit."""
    header, _ = pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=today() - timedelta(days=days_ago),
        method="bank_transfer",
        amount=D(amount),
        reference=reference,
        allocations=[Allocation(p.pk, D(a), _due(p)) for p, a in parts],
    )
    return header


def assert_identity(supplier_id: int) -> None:
    """closing == due - credit (no date_to). Add scenarios by building data through services and
    calling this; it needs no knowledge of how the data was made."""
    ledger = led.ledger_with_cost(supplier_id, per_page=1000)
    expected = sel.supplier_due_with_cost(supplier_id) - sel.supplier_credit_with_cost(supplier_id)
    assert ledger.closing == expected
    if ledger.rows:
        assert ledger.rows[-1].balance == ledger.closing


@pytest.fixture
def mixed(owner, supplier, variant):
    """P1 10 (-10 d), P2 20 (-6 d), P3 30 (-2 d). Header 15 (-5 d) = 10 on P1 + 5 on P2;
    header 25 (-3 d) = 10 on P2, 15 credit; single 12 on P3 (-1 d)."""
    p1 = _buy(owner, supplier, variant, "10.00", 10)
    p2 = _buy(owner, supplier, variant, "20.00", 6)
    p3 = _buy(owner, supplier, variant, "30.00", 2)
    h1 = _spread(owner, supplier, "15.00", [(p1, "10.00"), (p2, "5.00")], 5, "wire 1")
    h2 = _spread(owner, supplier, "25.00", [(p2, "10.00")], 3)
    s = _single(owner, p3, "12.00", 1, reference="cash 9")
    return p1, p2, p3, h1, h2, s


def _view(rows):
    return [(r.src, r.id, r.debit, r.credit, r.balance) for r in rows]


def test_order_and_running_balance(owner, supplier, mixed):
    p1, p2, p3, h1, h2, s = mixed
    ledger = led.ledger_with_cost(supplier.pk)
    assert _view(ledger.rows) == [
        ("purchase", p1.pk, D(10), 0, D(10)),
        ("purchase", p2.pk, D(20), 0, D(30)),
        ("header", h1.pk, 0, D(15), D(15)),
        ("header", h2.pk, 0, D(25), D(-10)),
        ("purchase", p3.pk, D(30), 0, D(20)),
        ("single", s.pk, 0, D(12), D(8)),
    ]
    assert [r.kind for r in ledger.rows] == [
        "purchase",
        "purchase",
        "payment",
        "payment",
        "purchase",
        "payment",
    ]
    assert ledger.opening == 0
    assert (ledger.total_purchases, ledger.total_paid, ledger.closing) == (D(60), D(52), D(8))
    assert (ledger.page, ledger.pages, ledger.has_next, ledger.untracked_count) == (1, 1, False, 0)
    single = ledger.rows[-1]
    assert (single.number, single.method, single.reference) == (p3.number, "cash", "cash 9")
    assert ledger.rows[0].number == p1.number and ledger.rows[0].invoice_ref == ""


def test_purchase_before_payment_on_the_same_day(owner, supplier, variant):
    p = _buy(owner, supplier, variant, "10.00", 0)
    h = _spread(owner, supplier, "4.00", [(p, "4.00")], 0)
    rows = led.ledger_with_cost(supplier.pk).rows
    assert [(r.src, r.id) for r in rows] == [("purchase", p.pk), ("header", h.pk)]


def test_header_with_credit_shows_allocations_and_credit_now(owner, supplier, mixed):
    p1, p2, _p3, h1, h2, _s = mixed
    rows = {(r.src, r.id): r for r in led.ledger_with_cost(supplier.pk).rows}
    first, second = rows[("header", h1.pk)], rows[("header", h2.pk)]
    assert first.origin == "payment" and first.credit == D(15) and first.credit_now == 0
    assert [(a.number, a.amount) for a in first.allocations] == [
        (p1.number, D(10)),
        (p2.number, D(5)),
    ]
    assert second.credit == D(25) and second.credit_now == D(15)
    assert [(a.number, a.amount) for a in second.allocations] == [(p2.number, D(10))]


def test_allocations_are_never_rows(owner, supplier, mixed):
    allocs = PurchasePayment.objects.filter(supplier_payment__supplier=supplier).count()
    assert allocs == 3
    ledger = led.ledger_with_cost(supplier.pk)
    assert len(ledger.rows) == 6  # 3 purchases + 2 headers + 1 single
    assert ledger.total_paid == D(52)  # 15 + 25 + 12, not 15 + 25 + 12 + 25


def test_opening_balance_with_date_from(owner, supplier, mixed):
    _, _, p3, _, h2, s = mixed
    ledger = led.ledger_with_cost(supplier.pk, date_from=today() - timedelta(days=3))
    assert ledger.opening == D(15)  # +10 -15 +20
    assert _view(ledger.rows) == [
        ("header", h2.pk, 0, D(25), D(-10)),
        ("purchase", p3.pk, D(30), 0, D(20)),
        ("single", s.pk, 0, D(12), D(8)),
    ]
    assert (ledger.total_purchases, ledger.total_paid, ledger.closing) == (D(30), D(37), D(8))


def test_date_to_cuts_the_end(owner, supplier, mixed):
    _, _, _, _, h2, _ = mixed
    ledger = led.ledger_with_cost(supplier.pk, date_to=today() - timedelta(days=3))
    assert [(r.src, r.id) for r in ledger.rows][-1] == ("header", h2.pk)
    assert len(ledger.rows) == 4
    assert ledger.closing == D(-10)
    both = led.ledger_with_cost(
        supplier.pk, date_from=today() - timedelta(days=6), date_to=today() - timedelta(days=3)
    )
    assert both.opening == D(10)
    assert [r.balance for r in both.rows] == [D(30), D(15), D(-10)]
    assert both.closing == D(-10)


def test_paging_carries_the_balance(owner, supplier, mixed):
    full = led.ledger_with_cost(supplier.pk)
    one = led.ledger_with_cost(supplier.pk, per_page=4, page=1)
    two = led.ledger_with_cost(supplier.pk, per_page=4, page=2)
    assert (one.pages, one.has_next, two.has_next, two.page) == (2, True, False, 2)
    assert len(one.rows) == 4 and len(two.rows) == 2
    assert [r.balance for r in one.rows + two.rows] == [r.balance for r in full.rows]
    assert two.closing == full.closing and two.total_purchases == full.total_purchases
    beyond = led.ledger_with_cost(supplier.pk, per_page=4, page=99)
    assert beyond.page == 2
    # with an opening balance
    a = led.ledger_with_cost(supplier.pk, date_from=today() - timedelta(days=3), per_page=2, page=2)
    assert a.opening == D(15) and [r.balance for r in a.rows] == [D(8)]


def test_empty_ledger(supplier):
    ledger = led.ledger_with_cost(supplier.pk)
    assert (ledger.rows, ledger.opening, ledger.closing, ledger.pages) == ([], 0, 0, 1)


def test_other_suppliers_are_not_mixed_in(owner, supplier, variant, mixed):
    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    q = _buy(owner, other, variant, "7.00", 1)
    ledger = led.ledger_with_cost(other.pk)
    assert [(r.src, r.id) for r in ledger.rows] == [("purchase", q.pk)]
    assert led.ledger_with_cost(supplier.pk).closing == D(8)


def test_voided_rows_hidden_then_shown_flagged_without_effect(owner, supplier, mixed):
    p1, p2, p3, h1, h2, s = mixed
    void_supplier_payment(h2.pk, actor=owner, reason="entered twice")
    void_payment(p3.pk, s.pk, actor=owner, reason="wrong amount")
    live = led.ledger_with_cost(supplier.pk)
    assert [(r.src, r.id) for r in live.rows] == [
        ("purchase", p1.pk),
        ("purchase", p2.pk),
        ("header", h1.pk),
        ("purchase", p3.pk),
    ]
    assert live.closing == D(60 - 15)
    shown = led.ledger_with_cost(supplier.pk, show_voided=True)
    assert [r.voided for r in shown.rows] == [False, False, False, True, False, True]
    assert [r.balance for r in shown.rows] == [D(10), D(30), D(15), D(15), D(45), D(45)]
    assert (shown.total_purchases, shown.total_paid, shown.closing) == (D(60), D(15), D(45))
    voided_header = shown.rows[3]
    assert voided_header.credit == D(25) and voided_header.credit_now == 0
    assert voided_header.allocations[0].voided is True
    assert_identity(supplier.pk)


def test_voided_purchase_listed_only_with_the_toggle(owner, supplier, variant):
    keep = _buy(owner, supplier, variant, "10.00", 2)
    gone = _buy(owner, supplier, variant, "99.00", 1)
    from apps.stock.services.purchases import void_purchase

    void_purchase(
        gone.pk,
        actor=owner,
        loaded_at=Purchase.objects.get(pk=gone.pk).updated_at,
        reason="mistake",
    )
    assert [r.id for r in led.ledger_with_cost(supplier.pk).rows] == [keep.pk]
    shown = led.ledger_with_cost(supplier.pk, show_voided=True)
    assert [(r.id, r.voided, r.debit) for r in shown.rows] == [
        (keep.pk, False, D(10)),
        (gone.pk, True, D(99)),
    ]
    assert shown.closing == D(10)


def test_untracked_purchases_left_out_and_counted(owner, supplier, variant):
    keep = _buy(owner, supplier, variant, "10.00", 2)
    old1 = _buy(owner, supplier, variant, "50.00", 3)
    old2 = _buy(owner, supplier, variant, "60.00", 4)
    Purchase.objects.filter(pk__in=[old1.pk, old2.pk]).update(pay_state=PayState.UNTRACKED)
    ledger = led.ledger_with_cost(supplier.pk)
    assert [r.id for r in ledger.rows] == [keep.pk]
    assert ledger.untracked_count == 2 and ledger.closing == D(10)
    assert_identity(supplier.pk)


def test_excl_iva_without_bill_total_is_flagged_and_uses_the_lines(owner, supplier, variant):
    p = _buy(owner, supplier, variant, "10.00", 1)
    Purchase.objects.filter(pk=p.pk).update(rates_include_vat=False)
    row = led.ledger_with_cost(supplier.pk).rows[0]
    assert row.bill_total_missing is True and row.debit == D(10)
    Purchase.objects.filter(pk=p.pk).update(bill_total=D("12.20"))
    row = led.ledger_with_cost(supplier.pk).rows[0]
    assert row.bill_total_missing is False and row.debit == D("12.20")


def test_sql_payable_equals_with_money_payable(owner, supplier, variant, variant2):
    plain = _buy(owner, supplier, variant, "10.00", 5)
    bill = _buy(owner, supplier, variant, "10.00", 4)
    Purchase.objects.filter(pk=bill.pk).update(bill_total=D("11.50"))
    zero = _buy(owner, supplier, variant2, "0.00", 3)
    many = receive(
        owner,
        (variant, 3, "1.10"),
        (variant2, 2, "2.35"),
        supplier_id=supplier.pk,
        date=today() - timedelta(days=2),
    )
    from apps.stock.services.purchases import void_purchase

    gone = _buy(owner, supplier, variant, "8.00", 1)
    void_purchase(
        gone.pk,
        actor=owner,
        loaded_at=Purchase.objects.get(pk=gone.pk).updated_at,
        reason="mistake",
    )
    expected = {
        r["id"]: r["payable"]
        for r in with_money(Purchase.objects.filter(supplier=supplier)).values("id", "payable")  # type: ignore[misc]
    }
    assert set(expected) == {plain.pk, bill.pk, zero.pk, many.pk, gone.pk}
    got = {
        r.id: r.debit
        for r in led.ledger_with_cost(supplier.pk, show_voided=True).rows
        if r.src == "purchase"
    }
    assert got == expected


def test_query_count_is_constant_per_page(owner, supplier, mixed, django_assert_num_queries):
    # rows (with the footer totals, one snapshot) + allocations (a header is on the page) + counts
    with django_assert_num_queries(3):
        led.ledger_with_cost(supplier.pk, per_page=3, page=1)  # a header is on the page
    with django_assert_num_queries(3):
        led.ledger_with_cost(supplier.pk, per_page=100)
    with django_assert_num_queries(3):
        led.ledger_with_cost(supplier.pk, date_from=today() - timedelta(days=4), show_voided=True)
    with CaptureQueriesContext(connection) as purchases_only:
        led.ledger_with_cost(supplier.pk, per_page=2)  # no header on the page: no allocations query
    assert len(purchases_only) == 2


def test_balance_identity_on_mixed_data(owner, supplier, variant, mixed):
    """Spreads with credit, single payments, then voids, all through the services."""
    _, _, p3, h1, h2, s = mixed
    assert_identity(supplier.pk)
    p4 = _buy(owner, supplier, variant, "40.00", 0)
    _spread(owner, supplier, "50.00", [(p4, _due(p4))], 0)  # whatever is due, rest is credit
    assert_identity(supplier.pk)
    void_payment(p3.pk, s.pk, actor=owner, reason="wrong")
    assert_identity(supplier.pk)
    void_supplier_payment(h1.pk, actor=owner, reason="wrong")
    assert_identity(supplier.pk)
    _single(owner, p3, _due(p3), 0)
    assert_identity(supplier.pk)
    void_supplier_payment(h2.pk, actor=owner, reason="wrong")
    assert_identity(supplier.pk)


# ---- identity after the credit flows (plan-020 A2), all through the services --------------------


def _edit_qty(p, owner, qty):
    (ln,) = post_lines(p)
    return update_purchase(
        p.pk,
        actor=owner,
        **edit_kwargs(p, lines=[LineEdit(ln.line_id, ln.variant_id, qty, ln.unit_cost)]),
    )


def test_identity_a_new_purchase_uses_the_credit(owner, supplier, variant):
    _spread(owner, supplier, "25.00", [], 3)  # all credit
    assert_identity(supplier.pk)
    p = _buy(owner, supplier, variant, "10.00")  # receive_purchase places 10.00 of the credit
    assert Purchase.objects.get(pk=p.pk).pay_state == "paid"
    assert_identity(supplier.pk)
    ledger = led.ledger_with_cost(supplier.pk)
    assert ledger.closing == D("-15.00")  # 15.00 credit is left


def test_identity_an_edit_that_lowers_the_total_trims_to_credit(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)  # 10.00
    _single(owner, p, "10.00")
    assert_identity(supplier.pk)
    _edit_qty(p, owner, 1)  # now 5.00: the single payment becomes an "overpaid" header
    assert_identity(supplier.pk)
    ledger = led.ledger_with_cost(supplier.pk)
    assert ledger.closing == D("-5.00")
    assert any(r.src == "header" and r.origin == "overpaid" for r in ledger.rows)


def test_identity_an_edit_trims_a_supplier_payment_back_to_credit(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)
    _spread(owner, supplier, "10.00", [(p, "10.00")])
    _edit_qty(p, owner, 1)
    assert_identity(supplier.pk)
    assert led.ledger_with_cost(supplier.pk).closing == D("-5.00")


def test_identity_a_purchase_void_returns_the_money_as_credit(owner, supplier, variant):
    p1 = _buy(owner, supplier, variant, "10.00")
    p2 = _buy(owner, supplier, variant, "10.00")
    _spread(owner, supplier, "10.00", [(p1, "10.00")])  # allocation on p1
    _single(owner, p2, "10.00")  # a single payment on p2
    assert_identity(supplier.pk)
    for p in (p1, p2):
        p.refresh_from_db()
        void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="wrong")
        assert_identity(supplier.pk)
    assert led.ledger_with_cost(supplier.pk).closing == D("-20.00")
    assert led.ledger_with_cost(supplier.pk, show_voided=True).rows  # voided rows listed
    assert_identity(supplier.pk)


def test_identity_convert_overpaid(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"))  # no supplier yet, as plan-018 allowed
    _single(owner, p, "10.00")
    _edit_qty(p, owner, 1)  # overpaid: paid 10.00 of 5.00
    Purchase.objects.filter(pk=p.pk).update(supplier=supplier)
    call_command("convert_overpaid", stdout=StringIO(), stderr=StringIO())
    assert_identity(supplier.pk)
    assert led.ledger_with_cost(supplier.pk).closing == D("-5.00")


def test_identity_an_overpaid_purchase_moved_from_no_supplier_to_a_supplier(
    owner, supplier, variant
):
    p = receive(owner, (variant, 2, "5.00"))  # no supplier
    _single(owner, p, "10.00")
    _edit_qty(p, owner, 1)  # overpaid: paid 10.00 of 5.00
    update_purchase(p.pk, actor=owner, **edit_kwargs(p, supplier_id=supplier.pk))  # none -> S
    assert_identity(supplier.pk)
    assert led.ledger_with_cost(supplier.pk).closing == D("-5.00")


def test_overpaid_count_counts_live_tracked_overpaid_purchases(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"))
    _single(owner, p, "10.00")
    _edit_qty(p, owner, 1)  # overpaid, no supplier: nothing converts
    assert led.ledger_with_cost(supplier.pk).overpaid_count == 0
    Purchase.objects.filter(pk=p.pk).update(supplier=supplier)
    ledger = led.ledger_with_cost(supplier.pk)
    assert ledger.overpaid_count == 1
    call_command("convert_overpaid", stdout=StringIO(), stderr=StringIO())
    assert led.ledger_with_cost(supplier.pk).overpaid_count == 0
    _buy(owner, supplier, variant, "10.00")  # a fully unpaid one is not overpaid
    assert led.ledger_with_cost(supplier.pk).overpaid_count == 0


def test_a_page_past_the_end_shows_the_last_page_with_the_same_totals(owner, supplier, mixed):
    full = led.ledger_with_cost(supplier.pk, per_page=2)
    past = led.ledger_with_cost(supplier.pk, per_page=2, page=99)
    assert past.page == full.pages and past.closing == full.closing
    assert past.rows[-1].balance == past.closing


# ---- plan-021: purchase returns (-) and refunds received (+) ------------------------------------


def _returned(owner, supplier, variant, qty=5, cost="4.00", back=5, days_ago=0, **kw):
    """Buy `qty` at `cost`, send `back` of them back; returns (purchase, lot, return)."""
    p, lot = buy(owner, supplier, variant, qty=qty, cost=cost, date=today() - timedelta(days=9))
    ret = make_return(
        owner, supplier, item(lot, back), date=today() - timedelta(days=days_ago), **kw
    )
    return p, lot, ret


def test_a_return_is_a_minus_row_and_never_a_payment(owner, supplier, variant):
    _, _, ret = _returned(owner, supplier, variant, credit_ref="NC-7")
    ledger = led.ledger_with_cost(supplier.pk)
    assert [r.kind for r in ledger.rows] == ["purchase", "return"]
    row = ledger.rows[1]
    assert (row.src, row.number, row.invoice_ref) == ("return", ret.number, "NC-7")
    assert (row.debit, row.credit, row.balance) == (D("0.00"), D("20.00"), D("0.00"))
    assert ledger.total_returns == D("20.00") and ledger.total_paid == D("0.00")
    assert not any(r.kind == "payment" for r in ledger.rows)  # its header is not a Payment row
    assert (ledger.total_debit, ledger.total_credit) == (D("20.00"), D("20.00"))


def test_a_refund_is_a_plus_row(owner, supplier, variant):
    _returned(owner, supplier, variant)
    refund(owner, supplier, "8.00", method="cash", reference="R1")
    ledger = led.ledger_with_cost(supplier.pk)
    row = ledger.rows[-1]
    assert (row.kind, row.src, row.method, row.reference) == ("refund", "refund", "cash", "R1")
    assert (row.debit, row.credit, row.balance) == (D("8.00"), D("0.00"), D("8.00"))
    assert ledger.total_refunds == D("8.00")
    assert ledger.closing == D("8.00")  # due 20.00, credit 20.00 - 8.00 = 12.00
    assert_identity(supplier.pk)


def test_the_voided_toggle_adds_zero_for_returns_and_refunds(owner, supplier, variant):
    _, _, ret = _returned(owner, supplier, variant)
    rf = refund(owner, supplier, "5.00")
    void_refund(rf.pk, actor=owner, reason="typo")
    void_return(ret.pk, actor=owner, reason="wrong")
    after = led.ledger_with_cost(supplier.pk, show_voided=True)
    assert {r.kind for r in after.rows if r.voided} == {"return", "refund"}
    live = led.ledger_with_cost(supplier.pk)
    assert [r.kind for r in live.rows] == ["purchase"]  # the voided ones are hidden
    assert after.closing == live.closing == D("20.00")  # a voided row adds 0
    assert after.total_returns == D("0.00") and after.total_refunds == D("0.00")
    assert_identity(supplier.pk)


def test_opening_with_from_includes_returns_and_refunds(owner, supplier, variant):
    _returned(owner, supplier, variant, days_ago=5)
    refund(owner, supplier, "6.00", paid_on=today() - timedelta(days=3))
    ledger = led.ledger_with_cost(supplier.pk, date_from=today() - timedelta(days=2))
    assert ledger.rows == []
    assert ledger.opening == D("6.00")
    assert ledger.closing == D("6.00")
    mid = led.ledger_with_cost(supplier.pk, date_from=today() - timedelta(days=4))
    assert mid.opening == D("0.00") and mid.total_refunds == D("6.00")
    assert mid.total_returns == D("0.00")


def test_identity_with_returns_refunds_and_voids(owner, supplier, variant):
    p1, _, ret1 = _returned(owner, supplier, variant, qty=5, back=3, days_ago=4)
    assert_identity(supplier.pk)
    _buy(owner, supplier, variant, "10.00", days_ago=2)  # uses 10.00 of the 12.00 credit
    assert_identity(supplier.pk)
    rf = refund(owner, supplier, "1.00")
    assert_identity(supplier.pk)
    _spread(owner, supplier, "6.00", [(p1, "2.00")], days_ago=1)
    assert_identity(supplier.pk)
    void_refund(rf.pk, actor=owner, reason="typo x")
    assert_identity(supplier.pk)
    void_return(ret1.pk, actor=owner, reason="wrong y")
    assert_identity(supplier.pk)
    assert led.ledger_with_cost(supplier.pk, show_voided=True).rows


def test_a_return_row_lists_the_purchases_paid_with_its_credit(owner, supplier, variant):
    _returned(owner, supplier, variant, back=1)  # 4.00 credit
    p2 = _buy(owner, supplier, variant, "10.00")  # 4.00 of the credit is placed on it
    row = next(r for r in led.ledger_with_cost(supplier.pk).rows if r.kind == "return")
    assert [(a.number, a.amount) for a in row.allocations] == [(p2.number, D("4.00"))]
    assert row.credit_now == D("0.00")


def test_returns_and_refunds_do_not_add_queries_per_row(owner, supplier, variant):
    _returned(owner, supplier, variant, back=1)
    refund(owner, supplier, "1.00")
    with CaptureQueriesContext(connection) as small:
        led.ledger_with_cost(supplier.pk)
    for _ in range(3):
        _, _, _r = _returned(owner, supplier, variant, back=1)
        refund(owner, supplier, "1.00")
    with CaptureQueriesContext(connection) as big:
        led.ledger_with_cost(supplier.pk)
    assert len(big) == len(small)
