"""Real-thread races on purchase returns, refunds and credit (plan-021 R1b). Each thread has its
own connection; `run_threads` closes it and fails the test when a thread hangs (a deadlock). After
every race the stock reconciliation checks must come back empty."""

import threading
import uuid
from decimal import Decimal

import pytest
from django.db import transaction

from apps.stock import checks
from apps.stock.errors import (
    LockedError,
    ShortStockError,
    StaleEditError,
    StockError,
    ValidationFailed,
)
from apps.stock.models import Purchase, PurchasePayment, PurchaseReturn, StockLot, SupplierRefund
from apps.stock.selectors import supplier_payments as sel
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchases import void_purchase
from apps.stock.services.refunds import add_refund
from apps.stock.services.returns import receive_return, void_return

from .purchase_helpers import edit_kwargs, post_lines, receive, today
from .reservation_helpers import hold_stock
from .return_helpers import buy, header_of, item, make_return
from .test_races_core import TIMEOUT, run_threads

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _ret(owner, supplier, *items, **kw):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("date", today())
    return receive_return(actor=owner, supplier_id=supplier.pk, lines=list(items), **kw)


def _refund(owner, supplier, amount):
    return add_refund(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=today(),
        method="cash",
        amount=D(amount),
    )


def _split(results, *refused: type[Exception]):
    """(successes, failures); a failure must be one of the expected refusals, never anything else
    (a deadlock, an IntegrityError at commit...)."""
    ok = [r for r in results if not isinstance(r, Exception)]
    bad = [r for r in results if isinstance(r, Exception)]
    assert all(isinstance(e, refused) for e in bad), bad
    return ok, bad


def _consistent() -> None:
    assert checks.run_checks() == []


def _same_start(*fns):
    barrier = threading.Barrier(len(fns))

    def wrap(fn):
        def run():
            barrier.wait(TIMEOUT)
            return fn()

        return run

    return run_threads(*(wrap(fn) for fn in fns))


def test_two_returns_of_one_lot_never_take_more_than_it_holds(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    a, b = item(lot, 3), item(lot, 3)
    ok, bad = _split(
        _same_start(lambda: _ret(owner, supplier, a), lambda: _ret(owner, supplier, b)),
        ValidationFailed,
    )
    assert len(ok) == 1 and len(bad) == 1
    lot.refresh_from_db()
    assert lot.qty_left == 2
    assert PurchaseReturn.objects.count() == 1
    assert sel.supplier_credit_with_cost(supplier.pk) == D("12.00")
    _consistent()


def test_two_returns_with_the_same_entry_key_make_one(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    key = uuid.uuid4()
    line = item(lot, 2)
    results = _same_start(
        lambda: _ret(owner, supplier, line, entry_key=key),
        lambda: _ret(owner, supplier, line, entry_key=key),
    )
    _split(results)
    assert sorted(created for _, created in results) == [False, True]
    assert PurchaseReturn.objects.count() == 1
    lot.refresh_from_db()
    assert lot.qty_left == 3
    _consistent()


def test_returns_of_two_lots_of_one_product_never_oversell_reserved_units(owner, supplier, variant):
    _, lot_a = buy(owner, supplier, variant, qty=3, cost="2.00")
    _, lot_b = buy(owner, supplier, variant, qty=3, cost="3.00")
    with transaction.atomic():  # the counter and its reservation rows commit together
        hold_stock(variant, 2)  # 6 on hand, 4 free
    a, b = item(lot_a, 3), item(lot_b, 3)
    ok, bad = _split(
        _same_start(lambda: _ret(owner, supplier, a), lambda: _ret(owner, supplier, b)),
        ShortStockError,
    )
    assert len(ok) == 1 and len(bad) == 1
    from apps.stock.models import VariantStock

    stock = VariantStock.objects.get(variant=variant)
    assert (stock.on_hand, stock.reserved) == (3, 2)
    _consistent()


def test_a_return_vs_a_purchase_edit_of_the_same_lot(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    (ln,) = post_lines(p)
    cut = edit_kwargs(p, lines=[LineEdit(ln.line_id, ln.variant_id, 2, ln.unit_cost)])

    def edit():
        return update_purchase(p.pk, actor=owner, **cut)

    ok, bad = _split(
        _same_start(lambda: _ret(owner, supplier, item(lot, 4)), edit),
        ValidationFailed,
        StockError,
    )
    assert len(ok) + len(bad) == 2 and len(ok) >= 1
    lot.refresh_from_db()
    returned = sum(ln.qty for ln in lot.return_lines.all())
    assert lot.qty_left == lot.qty_in - returned >= 0
    _consistent()


def test_a_return_vs_a_purchase_void_of_the_same_lot(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    p.refresh_from_db()

    def void():
        return void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="entered twice")

    ok, bad = _split(
        _same_start(lambda: _ret(owner, supplier, item(lot, 2)), void),
        ValidationFailed,
        LockedError,
        StockError,
    )
    assert len(ok) == 1 and len(bad) == 1
    p.refresh_from_db()
    lot.refresh_from_db()
    if PurchaseReturn.objects.exists():  # the return won: the purchase stays
        assert p.voided_at is None and lot.qty_left == 3
    else:  # the void won: nothing was returned
        assert p.voided_at is not None and lot.qty_left == 0
    _consistent()


def test_a_refund_vs_a_new_purchase_never_spend_the_credit_twice(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    make_return(owner, supplier, item(lot, 5))  # credit 20.00

    def buy_more():
        return receive(owner, (variant, 3, "4.00"), supplier_id=supplier.pk)  # payable 12.00

    results = _same_start(lambda: _refund(owner, supplier, "15.00"), buy_more)
    _split(results, ValidationFailed)
    placed = sum(
        (r.amount for r in PurchasePayment.objects.filter(voided_at__isnull=True)), D("0")
    ) - D("0")
    refunded = sum((r.amount for r in SupplierRefund.objects.all()), D("0"))
    assert placed + refunded <= D("20.00")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("20.00") - placed - refunded >= 0
    _consistent()


def test_two_refunds_never_take_more_than_the_credit(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    make_return(owner, supplier, item(lot, 5))  # 20.00
    ok, bad = _split(
        _same_start(
            lambda: _refund(owner, supplier, "12.00"), lambda: _refund(owner, supplier, "12.00")
        ),
        ValidationFailed,
    )
    assert len(ok) == 1 and len(bad) == 1
    assert sel.supplier_credit_with_cost(supplier.pk) == D("8.00")
    _consistent()


def test_a_refund_vs_voiding_the_return_that_funds_it(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))  # 20.00

    def void():
        return void_return(ret.pk, actor=owner, reason="entered by mistake")

    ok, bad = _split(
        _same_start(lambda: _refund(owner, supplier, "20.00"), void),
        ValidationFailed,
        LockedError,
    )
    assert len(ok) == 1 and len(bad) == 1  # never both: the refund would have no credit left
    assert sel.supplier_credit_with_cost(supplier.pk) >= 0
    _consistent()


def test_void_return_vs_a_trim_of_its_allocations_no_deadlock(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))  # 20.00
    nxt = receive(owner, (variant, 5, "4.00"), supplier_id=supplier.pk)  # uses all of it
    (ln,) = post_lines(nxt)
    trim = edit_kwargs(nxt, lines=[LineEdit(ln.line_id, ln.variant_id, 3, ln.unit_cost)])

    def edit():
        return update_purchase(nxt.pk, actor=owner, **trim)

    def void():
        return void_return(ret.pk, actor=owner, reason="entered by mistake")

    results = _same_start(void, edit)
    # both finish (the same lock order); the edit may lose to the void's pay-state refresh, which
    # moves updated_at: a 409, nothing half done
    _split(results, StaleEditError)
    ret.refresh_from_db()
    assert ret.voided_at is not None and header_of(ret).voided_at is not None
    assert not PurchasePayment.objects.filter(
        supplier_payment=header_of(ret), voided_at__isnull=True
    ).exists()
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")
    lot.refresh_from_db()
    assert lot.qty_left == 5
    nxt.refresh_from_db()
    assert nxt.pay_state in ("unpaid",)
    _consistent()


def test_void_return_vs_a_new_purchase_using_the_credit(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))  # 20.00

    def void():
        return void_return(ret.pk, actor=owner, reason="entered by mistake")

    def buy_more():
        return receive(owner, (variant, 2, "4.00"), supplier_id=supplier.pk)

    _split(_same_start(void, buy_more))
    ret.refresh_from_db()
    assert ret.voided_at is not None
    assert not PurchasePayment.objects.filter(
        supplier_payment__purchase_return=ret, voided_at__isnull=True
    ).exists()
    for p in Purchase.objects.filter(supplier=supplier, voided_at__isnull=True):
        assert p.pay_state in ("unpaid", "paid", "partial")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")
    _consistent()


def test_two_void_returns_of_the_same_return_void_it_once(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 2))

    def void():
        return void_return(ret.pk, actor=owner, reason="entered by mistake")

    results = _same_start(void, void)
    _split(results)
    assert sorted(r.voided for r in results) == [False, True]
    lot.refresh_from_db()
    assert lot.qty_left == 5
    assert StockLot.objects.get(pk=lot.pk).qty_left <= lot.qty_in
    _consistent()
