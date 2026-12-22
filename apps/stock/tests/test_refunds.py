"""plan-021 R1b: supplier refunds (`add_refund`, `void_refund`) and the net credit they leave."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

from apps.audit.models import ActivityLog
from apps.stock.errors import DuplicateEntryError, PermissionDeniedError, ValidationFailed
from apps.stock.models import PurchasePayment, Supplier, SupplierPayMethod, SupplierRefund
from apps.stock.selectors import supplier_payments as sel
from apps.stock.services.refunds import add_refund, void_refund
from apps.stock.services.supplier_payments import locked_credit

from .purchase_helpers import receive, today
from .return_helpers import buy, header_of, item, make_return, refund
from .test_supplier_payments import _pay

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


@pytest.fixture
def credited(owner, supplier, variant):
    """A supplier holding 20.00 of return credit."""
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    return make_return(owner, supplier, item(lot, 5))


def _try(owner, supplier, amount, **kw):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("paid_on", today())
    kw.setdefault("method", "bank_transfer")
    return add_refund(supplier.pk, actor=owner, amount=D(amount), **kw)


def test_a_refund_uses_the_credit(owner, supplier, credited):
    row, created = _try(owner, supplier, "7.50", reference="  BON 55 ", paid_on=today())
    assert created
    assert (row.amount, row.method, row.reference, row.paid_on, row.supplier_id) == (
        D("7.50"),
        "bank_transfer",
        "BON 55",
        today(),
        supplier.pk,
    )
    assert row.created_by_id == owner.pk and row.voided_at is None
    assert sel.supplier_credit_with_cost(supplier.pk) == D("12.50")
    assert sel.live_refunds_with_cost(supplier.pk) == D("7.50")
    assert locked_credit(supplier.pk) == D("12.50")
    log = ActivityLog.objects.get(action="stock.refund_added")
    assert (log.object_type, log.object_id) == ("stock.supplier", str(supplier.pk))
    assert log.data["amount"] == "7.50" and log.data["refund_id"] == row.pk
    assert "BON 55" not in str(log.data)


def test_the_whole_credit_can_be_refunded_but_not_a_cent_more(owner, supplier, credited):
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, "20.01")
    assert exc.value.errors["amount"] == ["This is more than the supplier's credit."]
    assert not SupplierRefund.objects.exists()
    _try(owner, supplier, "20.00")
    with pytest.raises(ValidationFailed):
        _try(owner, supplier, "0.01")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")


def test_a_supplier_without_credit_cannot_be_refunded(owner, supplier):
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, "1.00")
    assert "amount" in exc.value.errors


def test_credit_from_a_payment_and_from_a_return_add_up(owner, supplier, credited):
    _pay(owner, supplier, "5.00")  # +5.00 of plain credit
    _try(owner, supplier, "25.00")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")


def test_credit_used_by_a_purchase_cannot_be_refunded(owner, supplier, variant, credited):
    receive(owner, (variant, 4, "4.00"), supplier_id=supplier.pk)  # takes 16.00 of the 20.00
    with pytest.raises(ValidationFailed):
        _try(owner, supplier, "4.01")
    _try(owner, supplier, "4.00")


def test_the_credit_of_another_supplier_is_not_available(owner, supplier, credited):
    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    with pytest.raises(ValidationFailed):
        _try(owner, other, "1.00")


@pytest.mark.parametrize("amount", ["0", "-1.00", "1.005", "100000000.00"])
def test_bad_amounts_are_refused(owner, supplier, credited, amount):
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, amount)
    assert "amount" in exc.value.errors


def test_return_credit_is_never_a_refund_type(owner, supplier, credited):
    for method in ("return_credit", "", "gold"):
        with pytest.raises(ValidationFailed) as exc:
            _try(owner, supplier, "1.00", method=method)
        assert "method" in exc.value.errors


def test_bad_reference_and_date_are_refused(owner, supplier, credited):
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, "1.00", reference="x" * 81)
    assert "reference" in exc.value.errors
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, "1.00", paid_on=today() + timedelta(days=1))
    assert "paid_on" in exc.value.errors
    assert not SupplierRefund.objects.exists()


def test_floats_and_bad_keys_are_programming_errors(owner, supplier, credited):
    with pytest.raises(TypeError):
        add_refund(
            supplier.pk,
            actor=owner,
            entry_key=uuid.uuid4(),
            paid_on=today(),
            method="cash",
            amount=1.5,
        )
    with pytest.raises(TypeError):
        _try(owner, supplier, "1.00", entry_key="nope")


def test_only_the_owner_records_a_refund(owner, staff, customer, supplier, credited):
    for actor in (staff, customer, None):
        with pytest.raises(PermissionDeniedError):
            add_refund(
                supplier.pk,
                actor=actor,
                entry_key=uuid.uuid4(),
                paid_on=today(),
                method="cash",
                amount=D("1.00"),
            )
    assert not SupplierRefund.objects.exists()


def test_a_missing_supplier_raises_does_not_exist(owner):
    with pytest.raises(Supplier.DoesNotExist):
        add_refund(
            999_999,
            actor=owner,
            entry_key=uuid.uuid4(),
            paid_on=today(),
            method="cash",
            amount=D("1.00"),
        )


def test_replay(owner, make_user, supplier, credited):
    key = uuid.uuid4()
    first, _ = _try(owner, supplier, "5.00", entry_key=key)
    again, created = _try(owner, supplier, "9.00", entry_key=key)  # another body: ignored
    assert not created and again.pk == first.pk and SupplierRefund.objects.count() == 1
    with pytest.raises(DuplicateEntryError):
        _try(make_user("owner2@example.test", "owner"), supplier, "5.00", entry_key=key)
    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    with pytest.raises(DuplicateEntryError):
        _try(owner, other, "5.00", entry_key=key)


# ---- the new purchase may place only the net credit ---------------------------------------------


def test_place_credit_is_limited_to_the_net_credit(owner, supplier, variant, credited):
    refund(owner, supplier, "15.00")  # net credit 5.00
    nxt = receive(owner, (variant, 3, "4.00"), supplier_id=supplier.pk)  # payable 12.00
    (row,) = PurchasePayment.objects.filter(purchase=nxt)
    assert row.amount == D("5.00") and row.supplier_payment_id == header_of(credited).pk
    nxt.refresh_from_db()
    assert nxt.pay_state == "partial"
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")
    # the header itself stays gross (20.00 - 5.00 placed): the refunds are taken off per supplier
    (part,) = sel.credit_parts_with_cost(supplier.pk)
    assert part.free == D("15.00")


def test_a_refunded_supplier_with_no_net_credit_places_nothing(owner, supplier, variant, credited):
    refund(owner, supplier, "20.00")
    nxt = receive(owner, (variant, 1, "4.00"), supplier_id=supplier.pk)
    assert not PurchasePayment.objects.filter(purchase=nxt).exists()


# ---- void_refund --------------------------------------------------------------------------------


def test_void_brings_the_credit_back(owner, supplier, credited):
    row = refund(owner, supplier, "20.00")
    result = void_refund(row.pk, actor=owner, reason="the supplier bounced it")
    assert result.voided
    row.refresh_from_db()
    assert row.voided_at is not None and row.voided_by_id == owner.pk
    assert row.void_reason == "the supplier bounced it"
    assert sel.supplier_credit_with_cost(supplier.pk) == D("20.00")
    assert sel.live_refunds_with_cost(supplier.pk) == D("0.00")
    log = ActivityLog.objects.get(action="stock.refund_voided")
    assert log.object_id == str(supplier.pk) and log.data["refund_id"] == row.pk


def test_void_is_idempotent_and_the_credit_can_be_refunded_again(owner, supplier, credited):
    row = refund(owner, supplier, "20.00")
    assert void_refund(row.pk, actor=owner, reason="first").voided
    again = void_refund(row.pk, actor=owner, reason="second")
    assert not again.voided and again.refund.void_reason == "first"
    assert ActivityLog.objects.filter(action="stock.refund_voided").count() == 1
    refund(owner, supplier, "20.00")


def test_void_needs_the_owner_and_a_reason(owner, staff, supplier, credited):
    row = refund(owner, supplier, "5.00")
    with pytest.raises(PermissionDeniedError):
        void_refund(row.pk, actor=staff, reason="not allowed")
    for bad in ("", " ", "ab", "x" * 301):
        with pytest.raises(ValidationFailed):
            void_refund(row.pk, actor=owner, reason=bad)
    with pytest.raises(SupplierRefund.DoesNotExist):
        void_refund(999_999, actor=owner, reason="no such refund")
    row.refresh_from_db()
    assert row.voided_at is None


# ---- selectors ----------------------------------------------------------------------------------


def test_history_lists_refunds_and_the_void_page_reads_one(owner, supplier, credited):
    row = refund(owner, supplier, "5.00", reference="BON 9")
    void_refund(row.pk, actor=owner, reason="entered twice")
    (entry,) = [e for e in sel.supplier_history_with_cost(supplier.pk) if e["kind"] == "refund"]
    assert (entry["id"], entry["amount"], entry["method_label"], entry["reference"]) == (
        row.pk,
        D("5.00"),
        str(SupplierPayMethod.CASH.label),
        "BON 9",
    )
    assert entry["voided_at"] is not None and entry["void_reason"] == "entered twice"
    assert entry["author"] and entry["voided_by_name"]
    one = sel.supplier_refund_with_cost(supplier.pk, row.pk)
    assert (
        one is not None
        and one["amount"] == D("5.00")
        and one["method_label"] == str(SupplierPayMethod.CASH.label)
    )
    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    assert sel.supplier_refund_with_cost(other.pk, row.pk) is None


def test_net_credit_can_exclude_one_header(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    header, _ = _pay(owner, supplier, "10.00")  # after the purchase: nothing places it
    ret = make_return(owner, supplier, item(lot, 5))  # 20.00
    refund(owner, supplier, "25.00")
    assert sel.supplier_credit_with_cost(supplier.pk) == D("5.00")
    assert sel.supplier_credit_with_cost(supplier.pk, excluding_header=header.pk) == D("-5.00")
    assert sel.supplier_credit_with_cost(supplier.pk, excluding_header=header_of(ret).pk) == D(
        "-15.00"
    )


def test_net_credit_of_a_supplier_with_nothing_is_zero(supplier):
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")
    assert sel.live_refunds_with_cost(supplier.pk) == D("0.00")


def test_query_count_of_add_refund_is_pinned(owner, supplier, credited, django_assert_num_queries):
    key = uuid.uuid4()
    # replay, supplier lock, owner, replay, net credit, savepoint + insert + release, log
    with django_assert_num_queries(11):
        _try(owner, supplier, "1.00", entry_key=key)
    with django_assert_num_queries(1):
        _try(owner, supplier, "1.00", entry_key=key)
