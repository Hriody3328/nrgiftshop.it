"""plan-020 A1: supplier payments over several purchases (rules, service, selectors, DB guards)."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.stock import rules
from apps.stock.errors import (
    DuplicateEntryError,
    LockedError,
    PermissionDeniedError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import (
    Purchase,
    PurchasePayment,
    Supplier,
    SupplierPayment,
    SupplierPayMethod,
)
from apps.stock.selectors import supplier_payments as sel
from apps.stock.services.pay_state import refresh_pay_states
from apps.stock.services.purchase_payments import add_payment, void_payment
from apps.stock.services.purchases import void_purchase
from apps.stock.services.supplier_payments import (
    Allocation,
    allocation_key,
    lock_supplier,
    locked_credit,
    pay_supplier,
    void_supplier_payment,
)

from .purchase_helpers import receive, today

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _buy(owner, supplier, variant, cost="5.00", qty=2, days_ago=0):
    """A purchase of `qty` x `cost` (total qty*cost) dated `days_ago` days back."""
    return receive(
        owner,
        (variant, qty, cost),
        supplier_id=supplier.pk,
        date=today() - timedelta(days=days_ago),
    )


def _due(p) -> Decimal:
    row = next(r for r in sel.due_purchases_with_cost(p.supplier_id).rows if r["id"] == p.pk)
    return row["due"]


def _alloc(p, amount, due_seen=None) -> Allocation:
    return Allocation(p.pk, D(amount), _due(p) if due_seen is None else D(due_seen))


def _pay(owner, supplier, amount, rows=(), **kw):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("paid_on", today())
    kw.setdefault("method", "bank_transfer")
    kw.setdefault("reference", "")
    return pay_supplier(supplier.pk, actor=owner, amount=D(amount), allocations=list(rows), **kw)


def _state(p) -> str:
    return Purchase.objects.get(pk=p.pk).pay_state


def _live(header):
    return PurchasePayment.objects.filter(supplier_payment=header, voided_at__isnull=True)


@pytest.fixture
def two(owner, supplier, variant):
    """Two purchases of 10.00 each: the older (3 days ago) first."""
    return _buy(owner, supplier, variant, days_ago=3), _buy(owner, supplier, variant, days_ago=1)


# ---- the spread rule ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "dues", "expected"),
    [
        ("15", ["10", "10"], ["10", "5"]),
        ("25", ["10", "10"], ["10", "10"]),  # 5 stays unplaced (credit)
        ("0", ["10", "10"], ["0", "0"]),
        ("4", ["10", "10"], ["4", "0"]),
        ("20", ["10", "0", "10"], ["10", "0", "10"]),
        ("10", ["-3", "10"], ["0", "10"]),
        ("10", [], []),
        ("0.03", ["0.02", "0.02"], ["0.02", "0.01"]),
    ],
)
def test_spread_oldest_first(amount, dues, expected):
    got = rules.spread_oldest_first(D(amount), [D(x) for x in dues])
    assert got == [D(x) for x in expected]


# ---- pay_supplier ------------------------------------------------------------------------------


def test_pay_writes_one_header_and_one_allocation_per_purchase(owner, supplier, two):
    old, new = two
    key = uuid.uuid4()
    header, created = _pay(
        owner,
        supplier,
        "15.00",
        [_alloc(old, "10.00"), _alloc(new, "5.00")],
        entry_key=key,
        reference="  wire   7 ",
        method="cheque",
    )
    assert created
    assert (header.supplier_id, header.amount, header.reference, header.origin) == (
        supplier.pk,
        D("15.00"),
        "wire 7",
        "payment",
    )
    assert header.created_by == owner
    rows = {r.purchase_id: r for r in _live(header)}
    assert {k: v.amount for k, v in rows.items()} == {old.pk: D("10.00"), new.pk: D("5.00")}
    for pid, row in rows.items():  # the allocation copies the header
        assert (row.paid_on, row.method, row.reference) == (header.paid_on, "cheque", "wire 7")
        assert row.entry_key == allocation_key(key, pid)
        assert row.created_by == owner
    assert (_state(old), _state(new)) == ("paid", "partial")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")
    assert sel.supplier_due_with_cost(supplier.pk) == D("5.00")
    log = ActivityLog.objects.get(action="stock.supplier_payment_added")
    assert log.object_type == "stock.supplier" and log.object_id == str(supplier.pk)
    assert log.data["purchase_ids"] == [old.pk, new.pk]


def test_the_part_above_the_placed_sum_becomes_credit(owner, supplier, two):
    old, _ = two
    header, _created = _pay(owner, supplier, "30.00", [_alloc(old, "10.00")])
    assert _state(old) == "paid"
    assert sel.supplier_credit_with_cost(supplier.pk) == D("20.00")
    assert locked_credit(supplier.pk) == D("20.00")
    (part,) = sel.credit_parts_with_cost(supplier.pk)
    assert (part.payment_id, part.amount, part.free) == (header.pk, D("30.00"), D("20.00"))


def test_a_payment_with_no_allocations_is_all_credit(owner, supplier):
    header, _created = _pay(owner, supplier, "12.50")
    assert not PurchasePayment.objects.filter(supplier_payment=header).exists()
    assert sel.supplier_credit_with_cost(supplier.pk) == D("12.50")


def test_credit_parts_are_oldest_payment_first(owner, supplier):
    late, _ = _pay(owner, supplier, "5.00", paid_on=today())
    early, _ = _pay(owner, supplier, "7.00", paid_on=today() - timedelta(days=4))
    parts = sel.credit_parts_with_cost(supplier.pk)
    assert [p.payment_id for p in parts] == [early.pk, late.pk]


def test_amount_below_the_placed_sum_is_refused(owner, supplier, two):
    old, new = two
    with pytest.raises(ValidationFailed) as exc:
        _pay(owner, supplier, "14.00", [_alloc(old, "10.00"), _alloc(new, "5.00")])
    assert "amount" in exc.value.errors
    assert not SupplierPayment.objects.exists()


def test_a_part_above_the_due_is_refused(owner, supplier, two):
    old, _ = two
    with pytest.raises(ValidationFailed) as exc:
        _pay(owner, supplier, "11.00", [_alloc(old, "10.01")])
    assert "allocations" in exc.value.errors
    assert not PurchasePayment.objects.filter(supplier_payment__isnull=False).exists()


@pytest.mark.parametrize("bad", ["0", "-1", "0.001"])
def test_bad_amounts_are_refused(owner, supplier, two, bad):
    with pytest.raises(ValidationFailed):
        _pay(owner, supplier, "10.00", [Allocation(two[0].pk, D(bad), D("10.00"))])
    with pytest.raises(ValidationFailed):
        _pay(owner, supplier, bad)


def test_a_purchase_listed_twice_is_refused(owner, supplier, two):
    old, _ = two
    with pytest.raises(ValidationFailed):
        _pay(owner, supplier, "10.00", [_alloc(old, "5.00"), _alloc(old, "5.00")])


def test_stale_due_seen_is_a_409_and_writes_nothing(owner, supplier, two):
    old, _ = two
    shown = _due(old)
    add_payment(
        old.pk, actor=owner, entry_key=uuid.uuid4(), paid_on=today(), method="cash", amount=D("1")
    )
    with pytest.raises(StaleEditError):
        _pay(owner, supplier, "10.00", [_alloc(old, "9.00", due_seen=shown)])
    assert not SupplierPayment.objects.exists()
    assert _state(old) == "partial"


def test_replay_returns_the_first_payment_even_with_a_different_body(owner, supplier, two):
    old, new = two
    key = uuid.uuid4()
    first, created = _pay(owner, supplier, "10.00", [_alloc(old, "10.00")], entry_key=key)
    again, created_again = _pay(
        owner, supplier, "99.00", [_alloc(new, "5.00")], entry_key=key, method="cash"
    )
    assert created and not created_again
    assert again.pk == first.pk and again.amount == D("10.00")
    assert SupplierPayment.objects.count() == 1
    assert PurchasePayment.objects.filter(supplier_payment__isnull=False).count() == 1


def test_a_key_of_another_user_or_supplier_is_a_409(owner, make_user, supplier, two):
    old, _ = two
    key = uuid.uuid4()
    _pay(owner, supplier, "10.00", [_alloc(old, "10.00")], entry_key=key)
    other_owner = make_user("owner2@example.test", "owner")
    with pytest.raises(DuplicateEntryError):
        _pay(other_owner, supplier, "10.00", entry_key=key)
    elsewhere = Supplier.objects.create(name="Altro Srl")
    with pytest.raises(DuplicateEntryError):
        _pay(owner, elsewhere, "10.00", entry_key=key)


def test_only_the_owner_pays_a_supplier(staff, customer, supplier, two):
    old, _ = two
    for who in (staff, customer, None):
        with pytest.raises(PermissionDeniedError):
            _pay(who, supplier, "10.00", [_alloc(old, "10.00")])
    assert not SupplierPayment.objects.exists()


def test_a_voided_purchase_is_refused(owner, supplier, two):
    old, _ = two
    due = _due(old)
    void_purchase(
        old.pk, actor=owner, loaded_at=Purchase.objects.get(pk=old.pk).updated_at, reason="x y z"
    )
    with pytest.raises(LockedError):
        _pay(owner, supplier, "10.00", [Allocation(old.pk, D("10.00"), due)])
    assert old.pk not in {r["id"] for r in sel.due_purchases_with_cost(supplier.pk).rows}


def test_a_purchase_of_another_supplier_is_refused(owner, supplier, variant, two):
    other = Supplier.objects.create(name="Altro Srl")
    foreign = _buy(owner, other, variant)
    with pytest.raises(ValidationFailed):
        _pay(owner, supplier, "10.00", [Allocation(foreign.pk, D("10.00"), D("10.00"))])
    with pytest.raises(ValidationFailed):
        _pay(owner, supplier, "10.00", [Allocation(10**9, D("10.00"), D("10.00"))])


def test_excl_iva_without_a_bill_total_cannot_be_paid(owner, supplier, two):
    old, _ = two
    Purchase.objects.filter(pk=old.pk).update(rates_include_vat=False, bill_total=None)
    row = next(r for r in sel.due_purchases_with_cost(supplier.pk).rows if r["id"] == old.pk)
    assert row["bill_total_missing"] is True
    with pytest.raises(LockedError):
        _pay(owner, supplier, "10.00", [_alloc(old, "10.00")])


def test_a_new_header_can_pay_a_paid_up_purchase_never(owner, supplier, two):
    old, _ = two
    _pay(owner, supplier, "10.00", [_alloc(old, "10.00")])
    with pytest.raises(ValidationFailed):  # nothing due any more: not even listed
        _pay(owner, supplier, "1.00", [Allocation(old.pk, D("1.00"), D("0.00"))])


# ---- void_supplier_payment ---------------------------------------------------------------------


def test_void_voids_every_allocation_and_recomputes_the_states(owner, supplier, two):
    old, new = two
    header, _created = _pay(owner, supplier, "25.00", [_alloc(old, "10.00"), _alloc(new, "10.00")])
    assert (_state(old), _state(new)) == ("paid", "paid")
    result = void_supplier_payment(header.pk, actor=owner, reason="entered twice")
    assert result.voided
    assert [(r.purchase_id, r.number, r.amount) for r in result.reopened] == [
        (old.pk, old.number, D("10.00")),
        (new.pk, new.number, D("10.00")),
    ]
    header.refresh_from_db()
    assert header.voided_by == owner and header.void_reason == "entered twice"
    assert not _live(header).exists()
    assert (
        PurchasePayment.objects.filter(supplier_payment=header, voided_at__isnull=False).count()
        == 2
    )
    assert (_state(old), _state(new)) == ("unpaid", "unpaid")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")
    assert sel.supplier_due_with_cost(supplier.pk) == D("20.00")
    again = void_supplier_payment(header.pk, actor=owner, reason="entered twice")
    assert not again.voided and again.reopened == ()
    assert ActivityLog.objects.filter(action="stock.supplier_payment_voided").count() == 1


def test_void_removes_the_credit_of_a_header(owner, supplier):
    header, _ = _pay(owner, supplier, "9.00")
    void_supplier_payment(header.pk, actor=owner, reason="wrong supplier")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")


def test_void_needs_the_owner_and_a_reason(owner, staff, supplier, two):
    old, _ = two
    header, _ = _pay(owner, supplier, "10.00", [_alloc(old, "10.00")])
    with pytest.raises(PermissionDeniedError):
        void_supplier_payment(header.pk, actor=staff, reason="because")
    with pytest.raises(ValidationFailed):
        void_supplier_payment(header.pk, actor=owner, reason=" ")
    with pytest.raises(SupplierPayment.DoesNotExist):
        void_supplier_payment(10**9, actor=owner, reason="because")
    assert _live(header).count() == 1


def test_an_allocation_cannot_be_voided_on_its_own(owner, supplier, two):
    old, _ = two
    header, _ = _pay(owner, supplier, "10.00", [_alloc(old, "10.00")])
    row = _live(header).get()
    with pytest.raises(LockedError):
        void_payment(old.pk, row.pk, actor=owner, reason="no no no")
    row.refresh_from_db()
    assert row.voided_at is None and _state(old) == "paid"


def test_a_single_payment_can_still_be_voided(owner, supplier, two):
    old, _ = two
    pay, _ = add_payment(
        old.pk, actor=owner, entry_key=uuid.uuid4(), paid_on=today(), method="cash", amount=D("4")
    )
    void_payment(old.pk, pay.pk, actor=owner, reason="typo")
    assert _state(old) == "unpaid"


def test_lock_supplier_locks_the_row_and_refuses_a_missing_one(supplier):
    with transaction.atomic():
        assert lock_supplier(supplier.pk).pk == supplier.pk
    with pytest.raises(Supplier.DoesNotExist), transaction.atomic():
        lock_supplier(10**9)


# ---- the batch pay-state refresh ---------------------------------------------------------------


def test_refresh_pay_states_writes_only_what_it_must(owner, supplier, variant, two):
    old, new = two
    third = _buy(owner, supplier, variant)
    _pay(owner, supplier, "15.00", [_alloc(old, "10.00"), _alloc(new, "5.00")])
    Purchase.objects.filter(pk__in=[old.pk, new.pk, third.pk]).update(pay_state="unpaid")
    states = refresh_pay_states([old.pk, new.pk, third.pk, old.pk])
    assert states == {old.pk: "paid", new.pk: "partial", third.pk: "unpaid"}
    assert _state(old) == "paid" and _state(new) == "partial"
    assert refresh_pay_states([]) == {}


def test_refresh_pay_states_starts_tracking_an_untracked_purchase(owner, supplier, two):
    old, _ = two
    Purchase.objects.filter(pk=old.pk).update(pay_state="untracked")
    assert refresh_pay_states([old.pk]) == {old.pk: "untracked"}  # no payment row yet
    _pay(owner, supplier, "10.00", [Allocation(old.pk, D("10.00"), D("10.00"))])
    assert _state(old) == "paid"


# ---- selectors ---------------------------------------------------------------------------------


def test_due_purchases_oldest_first_with_a_hidden_flag(owner, supplier, variant):
    a = _buy(owner, supplier, variant, days_ago=5)
    c = _buy(owner, supplier, variant, days_ago=1)
    b = _buy(owner, supplier, variant, days_ago=3)
    got = sel.due_purchases_with_cost(supplier.pk)
    assert [r["id"] for r in got.rows] == [a.pk, b.pk, c.pk] and not got.more
    assert got.rows[0]["due"] == D("10.00") and got.rows[0]["total"] == D("10.00")
    limited = sel.due_purchases_with_cost(supplier.pk, limit=2)
    assert [r["id"] for r in limited.rows] == [a.pk, b.pk] and limited.more
    assert sel.due_purchases_with_cost(supplier.pk + 999).rows == []


def test_due_purchases_skip_paid_and_voided_ones(owner, supplier, variant, two):
    old, new = two
    _pay(owner, supplier, "10.00", [_alloc(old, "10.00")])
    void_purchase(
        new.pk, actor=owner, loaded_at=Purchase.objects.get(pk=new.pk).updated_at, reason="x y z"
    )
    assert sel.due_purchases_with_cost(supplier.pk).rows == []
    assert sel.supplier_due_with_cost(supplier.pk) == D("0.00")


def test_history_merges_headers_allocations_and_single_payments(owner, supplier, two):
    old, new = two
    add_payment(
        new.pk,
        actor=owner,
        entry_key=uuid.uuid4(),
        paid_on=today() - timedelta(days=2),
        method="cash",
        amount=D("2.00"),
    )
    header, _ = _pay(
        owner, supplier, "13.00", [_alloc(old, "10.00"), _alloc(new, "2.00")], paid_on=today()
    )
    gone, _ = _pay(owner, supplier, "1.00", paid_on=today() - timedelta(days=1))
    void_supplier_payment(gone.pk, actor=owner, reason="typo")
    rows = sel.supplier_history_with_cost(supplier.pk)
    assert [(r["kind"], r["id"]) for r in rows] == [
        ("supplier", header.pk),
        ("supplier", gone.pk),
        ("single", PurchasePayment.objects.get(supplier_payment__isnull=True).pk),
    ]
    top = rows[0]
    assert top["purchase_count"] == 2 and top["credit_now"] == D("1.00")
    assert [(a["number"], a["amount"]) for a in top["allocations"]] == [
        (old.number, D("10.00")),
        (new.number, D("2.00")),
    ]
    assert rows[1]["voided_at"] is not None and rows[1]["credit_now"] == D("0.00")
    assert rows[2]["number"] == new.number and rows[2]["method_label"] == str(
        SupplierPayMethod.CASH.label
    )
    # the single payments list never shows an allocation twice
    assert sum(1 for r in rows if r["kind"] == "single") == 1


def test_purchase_page_selectors(owner, supplier, two):
    old, new = two
    header, _ = _pay(owner, supplier, "15.00", [_alloc(old, "10.00"), _alloc(new, "5.00")])
    (row,) = sel.purchase_allocations_with_cost(old.pk)
    assert (row["amount"], row["total"], row["purchase_count"]) == (D("10.00"), D("15.00"), 2)
    assert row["supplier_payment_id"] == header.pk
    assert sel.allocation_ids(old.pk) == {_live(header).get(purchase=old).pk}
    assert sel.has_live_payment(old.pk)
    void_supplier_payment(header.pk, actor=owner, reason="typo")
    assert not sel.has_live_payment(old.pk)
    assert len(sel.allocation_ids(old.pk)) == 1  # voided rows still count as allocations


# ---- query counts ------------------------------------------------------------------------------


def test_query_counts_are_pinned(owner, supplier, variant, two, django_assert_num_queries):
    old, new = two
    third = _buy(owner, supplier, variant, days_ago=2)
    rows = [_alloc(old, "10.00"), _alloc(new, "10.00"), _alloc(third, "10.00")]
    # 3 reads outside the lock (replay), then supplier, owner, replay, purchases, money, counts,
    # header + 3 allocations (savepoint, insert, release each), refresh (1 read + 1 UPDATE per
    # state), log. Only the allocation inserts grow with the number of purchases.
    with django_assert_num_queries(24):
        header, _ = _pay(owner, supplier, "30.00", rows)
    with django_assert_num_queries(1):  # a replay is one lookup
        _pay(owner, supplier, "30.00", rows, entry_key=header.entry_key)
    with django_assert_num_queries(4):  # 1 + 1 + 1 (net credit: one statement) + 1
        sel.due_purchases_with_cost(supplier.pk)
        sel.supplier_due_with_cost(supplier.pk)
        sel.supplier_credit_with_cost(supplier.pk)
        sel.credit_parts_with_cost(supplier.pk)


# ---- DB guards ---------------------------------------------------------------------------------


def _sql(statement, params=None):
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def _violation_at_commit(action):
    """Run `action` in a savepoint, fire the deferred triggers, expect the violation."""
    try:
        with pytest.raises(IntegrityError), transaction.atomic():
            action()
            _sql("SET CONSTRAINTS ALL IMMEDIATE")
    finally:
        _sql("SET CONSTRAINTS ALL DEFERRED")


def _header(supplier, amount="10.00", **kw):
    kw.setdefault("paid_on", today())
    kw.setdefault("method", "cash")
    return SupplierPayment.objects.create(
        supplier=supplier, amount=D(amount), entry_key=uuid.uuid4(), **kw
    )


def _row(purchase, header, amount="1.00", **kw):
    kw.setdefault("paid_on", header.paid_on)
    kw.setdefault("method", header.method)
    kw.setdefault("reference", header.reference)
    return PurchasePayment.objects.create(
        purchase=purchase,
        supplier_payment=header,
        amount=D(amount),
        entry_key=uuid.uuid4(),
        **kw,
    )


def test_trigger_refuses_allocations_above_the_header_amount(supplier, two):
    old, new = two
    header = _header(supplier, "10.00")
    _row(old, header, "6.00")
    _violation_at_commit(lambda: _row(new, header, "4.01"))
    _row(new, header, "4.00")  # exactly the amount is fine
    _sql("SET CONSTRAINTS ALL IMMEDIATE")
    _sql("SET CONSTRAINTS ALL DEFERRED")


def test_trigger_ignores_voided_allocations_in_the_sum(owner, supplier, two):
    old, _ = two
    header = _header(supplier, "5.00")
    gone = _row(old, header, "5.00")
    PurchasePayment.objects.filter(pk=gone.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="trim"
    )
    _row(old, header, "5.00")
    _sql("SET CONSTRAINTS ALL IMMEDIATE")
    _sql("SET CONSTRAINTS ALL DEFERRED")


def test_trigger_refuses_a_voided_header_with_a_live_allocation(owner, supplier, two):
    old, _ = two
    header = _header(supplier, "10.00")
    _row(old, header, "2.00")
    _violation_at_commit(
        lambda: SupplierPayment.objects.filter(pk=header.pk).update(
            voided_at=timezone.now(), voided_by=owner, void_reason="x"
        )
    )


def test_trigger_refuses_an_allocation_that_differs_from_its_header(supplier, two):
    old, _ = two
    header = _header(supplier, "10.00", reference="r1")
    for bad in (
        {"paid_on": header.paid_on - timedelta(days=1)},
        {"method": "card"},
        {"reference": "r2"},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            _row(old, header, "1.00", **bad)


def test_trigger_refuses_a_purchase_of_another_supplier(owner, supplier, variant, two):
    other = Supplier.objects.create(name="Altro Srl")
    foreign = _buy(owner, other, variant)
    header = _header(supplier)
    with pytest.raises(IntegrityError), transaction.atomic():
        _row(foreign, header)
    with pytest.raises(IntegrityError), transaction.atomic():  # a purchase with no supplier
        _row(receive(owner, (variant, 1, "1.00")), header)


def test_the_header_is_append_only(owner, supplier):
    header = _header(supplier)
    for statement in (
        "UPDATE stock_supplierpayment SET amount = 99 WHERE id = %s",
        "UPDATE stock_supplierpayment SET paid_on = paid_on - 1 WHERE id = %s",
        "UPDATE stock_supplierpayment SET entry_key = gen_random_uuid() WHERE id = %s",
        "DELETE FROM stock_supplierpayment WHERE id = %s",
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            _sql(statement, [header.pk])
    SupplierPayment.objects.filter(pk=header.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="ok"
    )
    with pytest.raises(IntegrityError), transaction.atomic():  # a void happens once
        SupplierPayment.objects.filter(pk=header.pk).update(void_reason="again")


def test_header_check_constraints(supplier):
    for bad in ({"amount": D("0")}, {"method": "gold"}, {"origin": "overpaid"}):
        with pytest.raises(IntegrityError), transaction.atomic():
            _header(supplier, **{"amount": "5.00", **bad})


# ---- migration 0008 ----------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_migration_0008_goes_back_and_forward():
    from django.core.management import call_command
    from django.db.migrations.executor import MigrationExecutor

    def migrate(targets):
        MigrationExecutor(connection).migrate(targets)

    def latest():
        return MigrationExecutor(connection).loader.graph.leaf_nodes()

    def names(kind):
        with connection.cursor() as cur:
            cur.execute(
                "SELECT tgname FROM pg_trigger WHERE tgname LIKE %s AND NOT tgisinternal",
                [f"stock_{kind}%"],
            )
            return {r[0] for r in cur.fetchall()}

    try:
        migrate([("stock", "0007_purchase_confirm")])
        with connection.cursor() as cur:
            cur.execute("SELECT to_regclass('stock_supplierpayment')")
            assert cur.fetchone()[0] is None
        assert not names("supplierpayment")
        assert "stock_purchasepayment_void_only" in names("purchasepayment")  # 0006 stays
        migrate(latest())
        assert names("supplierpayment") == {
            "stock_supplierpayment_void_only",
            "stock_supplierpayment_no_delete",
            "stock_supplierpayment_invariant",
        }
        assert {
            "stock_purchasepayment_allocation_guard",
            "stock_purchasepayment_invariant",
        } <= names("purchasepayment")
        migrate([("stock", "0007_purchase_confirm")])  # and once more, with the table in place
        migrate(latest())
    finally:
        call_command("migrate", verbosity=0)
