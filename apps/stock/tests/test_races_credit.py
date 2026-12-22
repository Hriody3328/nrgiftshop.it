"""Real-thread races on supplier credit (plan-020 A2). Each thread has its own connection;
`run_threads` closes it and fails the test when a thread hangs (a deadlock)."""

import threading
import uuid
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.stock.models import Purchase, PurchasePayment, SupplierPayment
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchase_payments import add_payment
from apps.stock.services.purchases import LineInput, receive_purchase
from apps.stock.services.supplier_payments import Allocation, pay_supplier

from .purchase_helpers import edit_kwargs, post_lines, receive, today
from .test_races_core import TIMEOUT, run_threads

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _credit(supplier) -> Decimal:
    paid = SupplierPayment.objects.filter(supplier=supplier, voided_at__isnull=True).aggregate(
        t=Sum("amount")
    )["t"] or D("0")
    placed = PurchasePayment.objects.filter(
        supplier_payment__supplier=supplier,
        supplier_payment__voided_at__isnull=True,
        voided_at__isnull=True,
    ).aggregate(t=Sum("amount"))["t"] or D("0")
    return paid - placed


def _header(owner, supplier, amount, rows=()):
    return pay_supplier(
        supplier.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=today(),
        method="bank_transfer",
        amount=D(amount),
        allocations=list(rows),
    )[0]


def _recv(actor, supplier, variant, qty, cost="5.00"):
    return receive_purchase(
        actor=actor,
        entry_key=uuid.uuid4(),
        supplier_id=supplier.pk,
        date=today(),
        lines=[LineInput(variant.pk, qty, D(cost))],
    )


def _edit(p, actor, **over):
    return update_purchase(p.pk, actor=actor, **edit_kwargs(p, **over))


def _no_errors(results):
    errors = [r for r in results if isinstance(r, Exception)]
    assert not errors, errors


def test_two_purchases_saved_at_once_never_use_the_credit_twice(owner, staff, supplier, variant):
    _header(owner, supplier, "10.00")
    barrier = threading.Barrier(2)

    def go(actor):
        def run():
            barrier.wait(TIMEOUT)
            return _recv(actor, supplier, variant, 2)  # 10.00 each

        return run

    results = run_threads(go(owner), go(staff))
    _no_errors(results)
    used = PurchasePayment.objects.filter(supplier_payment__supplier=supplier).aggregate(
        t=Sum("amount")
    )["t"] or D("0")
    assert used == D("10.00") and _credit(supplier) == D("0.00")
    states = sorted(Purchase.objects.values_list("pay_state", flat=True))
    assert states == ["paid", "unpaid"]


def test_pay_supplier_vs_update_purchase_supplier_change_no_deadlock(owner, supplier, variant):
    due = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)
    moving = receive(owner, (variant, 1, "5.00"))
    barrier = threading.Barrier(2)

    def pay():
        barrier.wait(TIMEOUT)
        return _header(owner, supplier, "10.00", [Allocation(due.pk, D("10.00"), D("10.00"))])

    def move():
        barrier.wait(TIMEOUT)
        return _edit(moving, owner, supplier_id=supplier.pk)

    results = run_threads(pay, move)
    _no_errors(results)
    assert Purchase.objects.get(pk=moving.pk).supplier_id == supplier.pk
    assert Purchase.objects.get(pk=due.pk).pay_state == "paid"


def test_receive_vs_pay_supplier_vs_update_purchase(owner, staff, supplier, variant):
    q = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)  # due 10.00
    r = receive(owner, (variant, 1, "5.00"))
    barrier = threading.Barrier(3)

    def pay():
        barrier.wait(TIMEOUT)
        return _header(owner, supplier, "20.00", [Allocation(q.pk, D("10.00"), D("10.00"))])

    def buy():
        barrier.wait(TIMEOUT)
        return _recv(staff, supplier, variant, 1, "4.00")

    def edit():
        barrier.wait(TIMEOUT)
        (ln,) = post_lines(r)
        return _edit(
            r,
            owner,
            supplier_id=supplier.pk,
            lines=[LineEdit(ln.line_id, ln.variant_id, 3, ln.unit_cost)],
        )

    _no_errors(run_threads(pay, buy, edit))
    used_by_buy = PurchasePayment.objects.filter(
        supplier_payment__supplier=supplier, purchase__lines__unit_cost=D("4.00")
    ).aggregate(t=Sum("amount"))["t"] or D("0")
    assert used_by_buy in (D("0"), D("4.00"))  # before or after the 10.00 of credit arrived
    assert _credit(supplier) == D("10.00") - used_by_buy


def test_a_conversion_vs_pay_supplier_and_receive(owner, staff, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)  # 10.00
    add_payment(
        p.pk, actor=owner, entry_key=uuid.uuid4(), paid_on=today(), method="cash", amount=D("10.00")
    )
    barrier = threading.Barrier(3)

    def convert():
        barrier.wait(TIMEOUT)
        (ln,) = post_lines(p)
        return _edit(p, owner, lines=[LineEdit(ln.line_id, ln.variant_id, 1, ln.unit_cost)])

    def pay():
        barrier.wait(TIMEOUT)
        return _header(owner, supplier, "3.00")

    def buy():
        barrier.wait(TIMEOUT)
        return _recv(staff, supplier, variant, 3, "4.00")  # 12.00

    _no_errors(run_threads(convert, pay, buy))
    bought = Purchase.objects.exclude(pk=p.pk).get()
    used = PurchasePayment.objects.filter(purchase=bought, voided_at__isnull=True).aggregate(
        t=Sum("amount")
    )["t"] or D("0")
    # 5.00 came from the conversion and 3.00 from the payment; the new purchase took what it saw
    assert D("0") <= used <= D("8.00")
    assert _credit(supplier) == D("8.00") - used
    assert Purchase.objects.get(pk=p.pk).pay_state == "paid"


# ---- a void of a supplier payment against purchase changes ---------------------------------------


def _only_domain_errors(results):
    """A loser may be refused by a domain rule (StockError); a raw DB error would be a 500."""
    from apps.stock.errors import StockError

    bad = [r for r in results if isinstance(r, Exception) and not isinstance(r, StockError)]
    assert not bad, bad


def _invariants(*headers):
    for h in headers:
        h = SupplierPayment.objects.get(pk=h.pk)
        live = PurchasePayment.objects.filter(supplier_payment=h, voided_at__isnull=True).aggregate(
            t=Sum("amount")
        )["t"] or D("0")
        assert live <= h.amount
        if h.voided_at is not None:
            assert live == D("0")


def test_void_supplier_payment_vs_update_purchase_trim(owner, supplier, variant):
    from apps.stock.services.supplier_payments import void_supplier_payment

    p = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)  # 10.00
    header = _header(owner, supplier, "10.00", [Allocation(p.pk, D("10.00"), D("10.00"))])
    barrier = threading.Barrier(2)

    def void():
        barrier.wait(TIMEOUT)
        return void_supplier_payment(header.pk, actor=owner, reason="wrong")

    def trim():
        barrier.wait(TIMEOUT)
        (ln,) = post_lines(p)
        return _edit(p, owner, lines=[LineEdit(ln.line_id, ln.variant_id, 1, ln.unit_cost)])

    results = run_threads(void, trim)
    _only_domain_errors(results)
    _invariants(header)
    assert SupplierPayment.objects.get(pk=header.pk).voided_at is not None
    assert _credit(supplier) == D("0.00")  # a voided payment holds no credit


def test_void_supplier_payment_vs_void_purchase(owner, supplier, variant):
    from apps.stock.services.purchases import void_purchase
    from apps.stock.services.supplier_payments import void_supplier_payment

    p = receive(owner, (variant, 2, "5.00"), supplier_id=supplier.pk)
    header = _header(owner, supplier, "10.00", [Allocation(p.pk, D("10.00"), D("10.00"))])
    loaded_at = Purchase.objects.get(pk=p.pk).updated_at
    barrier = threading.Barrier(2)

    def void():
        barrier.wait(TIMEOUT)
        return void_supplier_payment(header.pk, actor=owner, reason="wrong")

    def void_p():
        barrier.wait(TIMEOUT)
        return void_purchase(p.pk, actor=owner, loaded_at=loaded_at, reason="mistake")

    results = run_threads(void, void_p)
    _only_domain_errors(results)
    _invariants(header)
    assert SupplierPayment.objects.get(pk=header.pk).voided_at is not None
    assert not PurchasePayment.objects.filter(purchase=p, voided_at__isnull=True).exists()


def test_void_supplier_payment_vs_receive_for_the_same_supplier(owner, staff, supplier, variant):
    from apps.stock.services.supplier_payments import void_supplier_payment

    header = _header(owner, supplier, "10.00")  # all credit
    barrier = threading.Barrier(2)

    def void():
        barrier.wait(TIMEOUT)
        return void_supplier_payment(header.pk, actor=owner, reason="wrong")

    def buy():
        barrier.wait(TIMEOUT)
        return _recv(staff, supplier, variant, 2, "5.00")  # 10.00

    results = run_threads(void, buy)
    _only_domain_errors(results)
    _invariants(header)
    assert SupplierPayment.objects.get(pk=header.pk).voided_at is not None
    assert _credit(supplier) == D("0.00")
