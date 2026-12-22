"""The batch balances (due, net credit) of the supplier list must equal the one-by-one selectors."""

import uuid
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.stock.models import Supplier
from apps.stock.selectors import supplier_payments as sel
from apps.stock.services.purchases import void_purchase
from apps.stock.services.refunds import void_refund
from apps.stock.services.returns import void_return
from apps.stock.services.supplier_payments import Allocation, pay_supplier, void_supplier_payment

from .purchase_helpers import receive, today
from .return_helpers import buy, item, make_return, refund

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


@pytest.fixture
def other(owner) -> Supplier:
    return Supplier.objects.create(name="Altro Srl", created_by=owner)


def _pay(owner, supplier, amount, rows=()):
    return pay_supplier(
        supplier.pk,
        actor=owner,
        amount=D(amount),
        allocations=list(rows),
        entry_key=uuid.uuid4(),
        paid_on=today(),
        method="bank_transfer",
        reference="",
    )[0]


def _same(*suppliers):
    got = sel.supplier_balances_with_cost()
    for s in suppliers:
        want = (sel.supplier_due_with_cost(s.pk), sel.supplier_credit_with_cost(s.pk))
        assert got[s.pk] == want, (s.name, got[s.pk], want)
        assert sel.supplier_balances_with_cost([s.pk]) == {s.pk: want}


def test_empty_and_no_activity(supplier, other):
    assert sel.supplier_balances_with_cost([]) == {}
    assert sel.supplier_balances_with_cost([supplier.pk]) == {supplier.pk: (D("0.00"), D("0.00"))}
    _same(supplier, other)


def test_dues_payments_and_credit_match(owner, supplier, other, variant):
    a = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)  # 10.00 due
    receive(owner, (variant, 1, "3.00"), supplier_id=supplier.pk)  # 3.00 due
    receive(owner, (variant, 4, "2.00"), supplier_id=other.pk)  # 8.00 due
    _same(supplier, other)
    assert sel.supplier_balances_with_cost()[supplier.pk][0] == D("13.00")
    _pay(owner, supplier, "4.00", [Allocation(a.pk, D("4.00"), D("10.00"))])  # part payment
    _same(supplier, other)
    _pay(owner, other, "20.00")  # unplaced: 20.00 credit, 8.00 still due
    _same(supplier, other)
    assert sel.supplier_balances_with_cost()[other.pk][1] == D("20.00")


def test_refund_return_and_voids_match(owner, supplier, other, variant):
    p, lot = buy(owner, supplier, variant, qty=5, cost="4.00")  # 20.00 due
    _same(supplier, other)
    ret = make_return(owner, supplier, item(lot, 2))  # 8.00 credit from the return
    _same(supplier, other)
    r = refund(owner, supplier, "3.00")
    _same(supplier, other)
    void_refund(r.pk, actor=owner, reason="typo")
    _same(supplier, other)
    pay = _pay(owner, other, "7.00")
    _same(supplier, other)
    void_supplier_payment(pay.pk, actor=owner, reason="typo")
    _same(supplier, other)
    void_return(ret.pk, actor=owner, reason="typo")
    _same(supplier, other)
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="typo")
    _same(supplier, other)
    assert sel.supplier_balances_with_cost()[supplier.pk] == (D("0.00"), D("0.00"))


def test_two_queries_for_many_suppliers(owner, supplier, other, variant):
    for _ in range(5):
        s = Supplier.objects.create(name=f"S{uuid.uuid4().hex[:6]}", created_by=owner)
        receive(owner, (variant, 1, "1.00"), supplier_id=s.pk)
    with CaptureQueriesContext(connection) as ctx:
        sel.supplier_balances_with_cost()
    assert len(ctx) == 2
