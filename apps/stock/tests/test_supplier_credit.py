"""plan-020 A2: supplier credit used by new purchases, and made by voids and edits."""

import uuid
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.db.models import Sum

from apps.audit.models import ActivityLog
from apps.stock.errors import ValidationFailed
from apps.stock.models import (
    Purchase,
    PurchasePayment,
    Supplier,
    SupplierPayment,
)
from apps.stock.selectors import supplier_payments as sel
from apps.stock.services import credit as credit_mod
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchase_payments import add_payment
from apps.stock.services.purchases import LineInput, receive_purchase, void_purchase
from apps.stock.services.supplier_payments import Allocation, pay_supplier

from .purchase_helpers import edit_kwargs, post_lines, receive, today

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _buy(actor, supplier, variant, cost="5.00", qty=2, **kw):
    """A purchase of qty x cost for the supplier (default total 10.00)."""
    return receive(actor, (variant, qty, cost), supplier_id=supplier.pk, **kw)


def _pay(owner, supplier, amount, rows=(), **kw):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("paid_on", today())
    kw.setdefault("method", "bank_transfer")
    kw.setdefault("reference", "")
    return pay_supplier(supplier.pk, actor=owner, amount=D(amount), allocations=list(rows), **kw)[0]


def _single(p, actor, amount, **kw):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("paid_on", today())
    kw.setdefault("method", "cash")
    return add_payment(p.pk, actor=actor, amount=D(amount), **kw)[0]


def _state(p) -> str:
    return Purchase.objects.get(pk=p.pk).pay_state


def _live(p):
    return PurchasePayment.objects.filter(purchase=p, voided_at__isnull=True)


def _edit_total(p, actor, qty):
    (ln,) = post_lines(p)
    return update_purchase(
        p.pk,
        actor=actor,
        **edit_kwargs(p, lines=[LineEdit(ln.line_id, ln.variant_id, qty, ln.unit_cost)]),
    )


@pytest.fixture
def other_supplier(owner) -> Supplier:
    return Supplier.objects.create(name="Altro Srl", created_by=owner)


def _credit(supplier) -> Decimal:
    return sel.supplier_credit_with_cost(supplier.pk)


# ---- a new purchase uses the credit ------------------------------------------------------------


def test_an_overpayment_becomes_credit_and_the_next_purchase_uses_it(owner, supplier, variant):
    first = _buy(owner, supplier, variant)  # 10.00
    row = Allocation(first.pk, D("10.00"), D("10.00"))
    _pay(owner, supplier, "25.00", [row])
    assert _credit(supplier) == D("15.00")
    second = _buy(owner, supplier, variant, cost="6.00")  # 12.00
    assert _state(second) == "paid"
    assert _credit(supplier) == D("3.00")
    third = _buy(owner, supplier, variant)  # 10.00, only 3.00 is left
    assert (_state(third), _credit(supplier)) == ("partial", D("0.00"))
    assert _live(third).get().amount == D("3.00")


def test_credit_goes_oldest_payment_first_capped_and_copies_the_header(owner, supplier, variant):
    old = _pay(owner, supplier, "4.00", paid_on=today() - timedelta(days=5), method="cheque")
    late = _pay(owner, supplier, "4.00", paid_on=today() - timedelta(days=1), reference="wire 9")
    purchase = _buy(owner, supplier, variant, cost="3.00")  # 6.00
    rows = list(_live(purchase).order_by("paid_on"))
    assert [(r.supplier_payment_id, r.amount) for r in rows] == [
        (old.pk, D("4.00")),
        (late.pk, D("2.00")),
    ]
    for row, header in zip(rows, (old, late), strict=True):
        assert (row.paid_on, row.method, row.reference) == (
            header.paid_on,
            header.method,
            header.reference,
        )
        assert row.created_by == owner
    assert len({r.entry_key for r in rows}) == 2
    assert _state(purchase) == "paid"
    assert _credit(supplier) == D("2.00")
    (log,) = ActivityLog.objects.filter(action="stock.purchase_created", object_id=str(purchase.pk))
    assert log.data["credit"] == "6.00"


def test_staff_purchases_use_credit_too(owner, staff, supplier, variant):
    _pay(owner, supplier, "10.00")
    purchase = _buy(staff, supplier, variant)
    assert _state(purchase) == "paid" and _live(purchase).get().created_by == staff


def test_a_purchase_without_a_supplier_never_uses_credit(owner, supplier, variant):
    _pay(owner, supplier, "10.00")
    purchase = receive(owner, (variant, 2, "5.00"))
    assert _state(purchase) == "unpaid" and not _live(purchase).exists()
    assert _credit(supplier) == D("10.00")


def test_credit_of_another_supplier_is_not_used(owner, supplier, other_supplier, variant):
    _pay(owner, other_supplier, "10.00")
    purchase = _buy(owner, supplier, variant)
    assert _state(purchase) == "unpaid"
    assert _credit(other_supplier) == D("10.00")


def test_a_voided_supplier_payment_is_not_credit(owner, supplier, variant):
    from apps.stock.services.supplier_payments import void_supplier_payment

    header = _pay(owner, supplier, "10.00")
    void_supplier_payment(header.pk, actor=owner, reason="wrong")
    assert _state(_buy(owner, supplier, variant)) == "unpaid"


def test_a_free_purchase_takes_no_credit(owner, supplier, variant):
    _pay(owner, supplier, "10.00")
    purchase = _buy(owner, supplier, variant, cost="0.00")
    assert not _live(purchase).exists() and _credit(supplier) == D("10.00")


def test_the_cap_stops_placing_credit(owner, supplier, variant, monkeypatch):
    monkeypatch.setattr(credit_mod, "MAX_PAYMENTS", 2)
    for _ in range(3):
        _pay(owner, supplier, "2.00")
    purchase = _buy(owner, supplier, variant)  # 10.00: only two payment rows are placed
    assert _live(purchase).count() == 2 and _credit(supplier) == D("2.00")
    assert _state(purchase) == "partial"


def test_a_replay_shows_the_stored_credit_and_adds_no_rows(owner, supplier, variant):
    _pay(owner, supplier, "6.00")
    key = uuid.uuid4()
    lines = [LineInput(variant.pk, 2, D("5.00"))]
    kw = {"entry_key": key, "supplier_id": supplier.pk, "date": today(), "lines": lines}
    purchase, created = receive_purchase(actor=owner, **kw)
    assert created
    assert sel.credit_used_with_cost(purchase.pk) == (D("6.00"), D("4.00"))
    _pay(owner, supplier, "50.00")  # the supplier's credit changed meanwhile
    again, created_again = receive_purchase(actor=owner, **kw)
    assert (created_again, again.pk) == (False, purchase.pk)
    assert sel.credit_used_with_cost(purchase.pk) == (D("6.00"), D("4.00"))
    assert _live(purchase).count() == 1 and Purchase.objects.count() == 1
    assert _credit(supplier) == D("50.00")


def test_the_loser_of_an_entry_key_race_places_nothing(owner, supplier, variant):
    _pay(owner, supplier, "10.00")
    key = uuid.uuid4()
    kw = {"entry_key": key, "supplier_id": supplier.pk, "date": today()}
    receive_purchase(actor=owner, lines=[LineInput(variant.pk, 1, D("4.00"))], **kw)
    receive_purchase(actor=owner, lines=[LineInput(variant.pk, 1, D("4.00"))], **kw)
    assert PurchasePayment.objects.count() == 1 and _credit(supplier) == D("6.00")


def test_a_bad_supplier_is_still_a_validation_error(owner, variant):
    with pytest.raises(ValidationFailed) as exc:
        receive_purchase(
            actor=owner,
            entry_key=uuid.uuid4(),
            supplier_id=10**9,
            date=today(),
            lines=[LineInput(variant.pk, 1, D("1.00"))],
        )
    assert "supplier" in exc.value.errors


# ---- void purchase -----------------------------------------------------------------------------


def _void(p, actor):
    p.refresh_from_db()
    return void_purchase(p.pk, actor=actor, loaded_at=p.updated_at, reason="mistake")


def test_void_purchase_returns_allocations_to_credit(owner, supplier, variant):
    p = _buy(owner, supplier, variant)
    header = _pay(owner, supplier, "10.00", [Allocation(p.pk, D("10.00"), D("10.00"))])
    assert _credit(supplier) == D("0.00")
    _void(p, owner)
    assert _credit(supplier) == D("10.00")
    assert not _live(p).exists()
    assert PurchasePayment.objects.get(supplier_payment=header).voided_at is not None
    assert SupplierPayment.objects.get(pk=header.pk).voided_at is None
    # the voided purchase's money can be used by the next purchase
    assert _state(_buy(owner, supplier, variant)) == "paid"


def test_void_purchase_turns_single_payments_into_credit_headers(owner, supplier, variant):
    p = _buy(owner, supplier, variant)
    a = _single(p, owner, "3.00", paid_on=today() - timedelta(days=2), reference="r1")
    b = _single(p, owner, "2.00", method="card")
    _void(p, owner)
    headers = list(SupplierPayment.objects.filter(source_purchase=p).order_by("id"))
    assert [(h.origin, h.amount, h.paid_on, h.method, h.reference) for h in headers] == [
        ("overpaid", D("3.00"), a.paid_on, "cash", "r1"),
        ("overpaid", D("2.00"), b.paid_on, "card", ""),
    ]
    assert all(h.supplier_id == supplier.pk and h.created_by == owner for h in headers)
    assert len({h.entry_key for h in headers}) == 2
    assert _credit(supplier) == D("5.00")
    assert not _live(p).exists()
    (log,) = ActivityLog.objects.filter(action="stock.purchase_voided")
    assert (log.data["payments"], log.data["paid"], log.data["credit_made"]) == (2, "5.00", "5.00")


def test_void_purchase_without_a_supplier_keeps_plan_018(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    _single(p, owner, "4.00")
    _void(p, owner)
    assert not SupplierPayment.objects.exists()
    assert not _live(p).exists() and PurchasePayment.objects.count() == 1


def test_void_purchase_mixed_allocation_and_single(owner, supplier, variant):
    p = _buy(owner, supplier, variant)
    _pay(owner, supplier, "6.00", [Allocation(p.pk, D("6.00"), D("10.00"))])
    _single(p, owner, "4.00")
    _void(p, owner)
    assert _credit(supplier) == D("10.00")
    assert SupplierPayment.objects.filter(origin="overpaid", amount=D("4.00")).count() == 1


# ---- edit lowering the total -------------------------------------------------------------------


def test_edit_trims_allocations_newest_first_then_converts_singles(owner, supplier, variant):
    p = _buy(owner, supplier, variant, cost="5.00", qty=4)  # 20.00
    old = _pay(owner, supplier, "6.00", [Allocation(p.pk, D("6.00"), D("20.00"))])
    new = _pay(owner, supplier, "5.00", [Allocation(p.pk, D("5.00"), D("14.00"))])
    single = _single(p, owner, "9.00")  # paid 20.00 in all
    assert _state(p) == "paid"
    _edit_total(p, owner, qty=2)  # payable 10.00: 10.00 too much
    # newest allocation (5.00) goes whole, then 5.00 of the older (6.00 -> 1.00); the single stays
    alloc = {r.supplier_payment_id: r.amount for r in _live(p) if r.supplier_payment_id}
    assert alloc == {old.pk: D("1.00")} and new.pk not in alloc
    assert _live(p).get(supplier_payment__isnull=True).amount == D("9.00") == single.amount
    assert sum((r.amount for r in _live(p)), D("0")) == D("10.00") and _state(p) == "paid"
    assert _credit(supplier) == D("10.00")  # 5.00 + 5.00 back on the two headers
    assert not SupplierPayment.objects.filter(origin="overpaid").exists()


def test_edit_converts_single_payments_into_a_credit_header(owner, supplier, variant):
    p = _buy(owner, supplier, variant)  # 10.00
    paid_on = today() - timedelta(days=3)
    s = _single(p, owner, "10.00", paid_on=paid_on, method="card", reference="TR 1")
    _edit_total(p, owner, qty=1)  # payable 5.00
    assert _state(p) == "paid"
    (header,) = SupplierPayment.objects.filter(source_purchase=p)
    assert (header.origin, header.amount, header.paid_on, header.method, header.reference) == (
        "overpaid",
        D("5.00"),
        paid_on,
        "card",
        "TR 1",
    )
    assert header.supplier_id == supplier.pk and header.created_by == owner
    (fit,) = _live(p)
    assert (fit.amount, fit.paid_on, fit.method, fit.reference) == (
        D("5.00"),
        paid_on,
        "card",
        "TR 1",
    )
    assert fit.pk != s.pk and PurchasePayment.objects.get(pk=s.pk).voided_at is not None
    assert _credit(supplier) == D("5.00")
    (log,) = ActivityLog.objects.filter(action="stock.purchase_updated")
    assert log.data["credit"] == {"trimmed": "0.00", "converted": "5.00"}
    # the credit is used by the next purchase of the supplier
    assert _state(_buy(owner, supplier, variant)) == "partial"
    assert _credit(supplier) == D("0.00")


def test_edit_converting_a_whole_payment_leaves_no_fitting_part(owner, supplier, variant):
    p = _buy(owner, supplier, variant)  # 10.00
    _single(p, owner, "4.00")
    _single(p, owner, "6.00")
    _edit_total(p, owner, qty=1)  # payable 5.00: the newest (6.00) -> 1.00 fits, 5.00 cut
    amounts = sorted(r.amount for r in _live(p))
    assert amounts == [D("1.00"), D("4.00")]
    assert _credit(supplier) == D("5.00") and _state(p) == "paid"


def test_cash_out_by_date_is_unchanged_by_a_conversion(owner, supplier, variant):
    p = _buy(owner, supplier, variant)
    day = today() - timedelta(days=2)
    _single(p, owner, "10.00", paid_on=day)

    def cash_out() -> Decimal:
        singles = PurchasePayment.objects.filter(
            paid_on=day, supplier_payment__isnull=True, voided_at__isnull=True
        ).aggregate(t=Sum("amount"))["t"] or D("0")
        heads = SupplierPayment.objects.filter(paid_on=day, voided_at__isnull=True).aggregate(
            t=Sum("amount")
        )["t"] or D("0")
        return singles + heads

    assert cash_out() == D("10.00")
    _edit_total(p, owner, qty=1)
    assert cash_out() == D("10.00")


def test_a_staff_edit_converts_too_and_the_header_is_theirs(owner, staff, supplier, variant):
    p = _buy(staff, supplier, variant)
    _single(p, staff, "10.00")
    _edit_total(p, staff, qty=1)
    assert _credit(supplier) == D("5.00")
    assert SupplierPayment.objects.get(source_purchase=p).created_by == staff


def test_edit_raising_the_total_places_no_credit(owner, supplier, variant):
    p = _buy(owner, supplier, variant)
    _single(p, owner, "10.00")
    _pay(owner, supplier, "20.00")  # credit that must not move
    _edit_total(p, owner, qty=4)
    assert _state(p) == "partial" and _live(p).count() == 1
    assert _credit(supplier) == D("20.00")


def test_edit_at_the_payment_cap_is_refused_and_nothing_is_written(
    owner, supplier, variant, monkeypatch
):
    p = _buy(owner, supplier, variant)  # 10.00
    _single(p, owner, "6.00")
    _single(p, owner, "4.00")
    monkeypatch.setattr(credit_mod, "MAX_PAYMENTS", 2)
    rows_before = PurchasePayment.objects.count()
    with pytest.raises(ValidationFailed) as exc:
        _edit_total(p, owner, qty=1)  # payable 5.00: the newest 4.00 and 1.00 of 6.00 -> a refill
    assert "__all__" in exc.value.errors
    assert PurchasePayment.objects.count() == rows_before
    assert not SupplierPayment.objects.exists()
    assert Purchase.objects.get(pk=p.pk).lines.get().qty == 2  # the edit left no trace


def test_a_purchase_without_a_supplier_just_shows_overpaid(owner, variant):
    p = receive(owner, (variant, 2, "5.00"))
    _single(p, owner, "10.00")
    _edit_total(p, owner, qty=1)
    assert not SupplierPayment.objects.exists()
    assert _live(p).get().amount == D("10.00") and _state(p) == "paid"


# ---- the supplier change rule ------------------------------------------------------------------


def _edit_supplier(p, actor, supplier_id):
    return update_purchase(p.pk, actor=actor, **edit_kwargs(p, supplier_id=supplier_id))


def test_supplier_change_is_refused_while_there_is_a_live_payment(
    owner, supplier, other_supplier, variant
):
    p = _buy(owner, supplier, variant)
    single = _single(p, owner, "1.00")
    for target in (other_supplier.pk, None):
        with pytest.raises(ValidationFailed) as exc:
            _edit_supplier(p, owner, target)
        assert "supplier" in exc.value.errors
    assert Purchase.objects.get(pk=p.pk).supplier_id == supplier.pk
    # a voided payment no longer holds the supplier
    PurchasePayment.objects.filter(pk=single.pk).update(
        voided_at=single.created_at, voided_by=owner, void_reason="x"
    )
    _edit_supplier(p, owner, other_supplier.pk)
    assert Purchase.objects.get(pk=p.pk).supplier_id == other_supplier.pk


def test_supplier_change_is_refused_with_an_allocation_too(
    owner, supplier, other_supplier, variant
):
    p = _buy(owner, supplier, variant)
    _pay(owner, supplier, "4.00", [Allocation(p.pk, D("4.00"), D("10.00"))])
    with pytest.raises(ValidationFailed):
        _edit_supplier(p, owner, other_supplier.pk)


def test_supplier_change_is_free_without_payments(owner, supplier, other_supplier, variant):
    p = _buy(owner, supplier, variant)
    _edit_supplier(p, owner, other_supplier.pk)
    assert Purchase.objects.get(pk=p.pk).supplier_id == other_supplier.pk
    _edit_supplier(p, owner, None)
    assert Purchase.objects.get(pk=p.pk).supplier_id is None


def test_none_to_a_supplier_is_allowed_even_with_payments(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"))
    _single(p, owner, "4.00")
    _edit_supplier(p, owner, supplier.pk)
    assert Purchase.objects.get(pk=p.pk).supplier_id == supplier.pk
    with pytest.raises(ValidationFailed):  # and now it is held
        _edit_supplier(p, owner, None)


# ---- convert_overpaid --------------------------------------------------------------------------


def _overpaid_purchase(owner, supplier, variant):
    """An overpaid purchase as plan-018 left them: made without a supplier, then given one."""
    p = receive(owner, (variant, 2, "5.00"))
    _single(p, owner, "10.00", paid_on=today() - timedelta(days=1), method="card")
    _edit_total(p, owner, qty=1)  # no supplier: stays overpaid (paid 10.00 > payable 5.00)
    Purchase.objects.filter(pk=p.pk).update(supplier=supplier)
    return p


def _run(*args) -> str:
    out = StringIO()
    call_command("convert_overpaid", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def test_convert_overpaid_converts_and_is_idempotent(owner, supplier, variant):
    p = _overpaid_purchase(owner, supplier, variant)
    out = _run()
    assert "converted" in out
    assert _credit(supplier) == D("5.00") and _state(p) == "paid"
    (header,) = SupplierPayment.objects.filter(source_purchase=p)
    assert (header.origin, header.amount, header.method) == ("overpaid", D("5.00"), "card")
    assert header.created_by is None  # SYSTEM
    assert sum((r.amount for r in _live(p)), D("0")) == D("5.00")
    (log,) = ActivityLog.objects.filter(action="stock.overpaid_converted")
    assert log.actor is None and log.object_id == str(p.pk)
    snapshot = (PurchasePayment.objects.count(), SupplierPayment.objects.count())
    out = _run()
    assert "nothing to do" in out
    assert (PurchasePayment.objects.count(), SupplierPayment.objects.count()) == snapshot
    assert ActivityLog.objects.filter(action="stock.overpaid_converted").count() == 1


def test_convert_overpaid_dry_run_writes_nothing(owner, supplier, variant):
    p = _overpaid_purchase(owner, supplier, variant)
    snapshot = (PurchasePayment.objects.count(), SupplierPayment.objects.count())
    out = _run("--dry-run")
    assert p.number in out and "would convert 5.00" in out
    assert (PurchasePayment.objects.count(), SupplierPayment.objects.count()) == snapshot
    assert not ActivityLog.objects.filter(action="stock.overpaid_converted").exists()


def test_convert_overpaid_leaves_purchases_without_a_supplier(owner, supplier, variant):
    p = receive(owner, (variant, 2, "5.00"))
    _single(p, owner, "10.00")
    _edit_total(p, owner, qty=1)  # overpaid, no supplier
    assert "nothing to do" in _run()
    assert not SupplierPayment.objects.exists()
