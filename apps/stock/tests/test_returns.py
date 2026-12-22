"""plan-021 R1b: purchase returns (`receive_return`, `void_return`) and what they do to credit,
purchases and the edit rules."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import User
from apps.audit.models import ActivityLog
from apps.stock.errors import (
    DuplicateEntryError,
    LockedError,
    PermissionDeniedError,
    ShortStockError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import (
    MovementKind,
    PurchasePayment,
    PurchaseReturn,
    StockMovement,
    Supplier,
    SupplierPayment,
    SupplierPayMethod,
    VariantStock,
)
from apps.stock.selectors import purchases as purchase_sel
from apps.stock.selectors import supplier_payments as sel
from apps.stock.services.purchase_edit import LineEdit, update_purchase
from apps.stock.services.purchases import void_purchase
from apps.stock.services.returns import ReturnLineInput, receive_return, void_return
from apps.stock.services.supplier_payments import void_supplier_payment

from .purchase_helpers import edit_kwargs, lot_of, post_lines, receive, today
from .reservation_helpers import hold_stock
from .return_helpers import buy, header_of, item, make_return, refund

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


def _stock(variant) -> VariantStock:
    return VariantStock.objects.get(variant=variant)


def _try(owner, supplier, *lines, **kw):
    kw.setdefault("entry_key", uuid.uuid4())
    kw.setdefault("date", today())
    return receive_return(actor=owner, supplier_id=supplier.pk, lines=list(lines), **kw)


# ---- the happy path -----------------------------------------------------------------------------


def test_a_return_takes_units_from_the_chosen_lot_and_books_a_linked_movement(
    owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    on_hand = _stock(variant).on_hand
    ret = make_return(owner, supplier, item(lot, 2), credit_ref="CN-7", note="damaged on arrival")
    lot.refresh_from_db()
    assert lot.qty_left == 3 and lot.qty_in == 5
    assert _stock(variant).on_hand == on_hand - 2
    (line,) = ret.lines.all()
    assert (line.lot_id, line.qty, line.unit_cost, line.cost_includes_vat, line.position) == (
        lot.pk,
        2,
        D("4.00"),
        True,
        0,
    )
    move = StockMovement.objects.get(purchase_return_line=line)
    assert (move.kind, move.on_hand_delta, move.damaged_delta, move.lot_id) == (
        MovementKind.SUPPLIER_RETURN,
        -2,
        0,
        lot.pk,
    )
    assert move.supplier_credit_id is None and move.user_id == owner.pk
    assert (ret.credit_ref, ret.note, ret.supplier_id) == (
        "CN-7",
        "damaged on arrival",
        supplier.pk,
    )


def test_the_credit_header_follows_the_return(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 3))
    h = header_of(ret)
    assert h.origin == "return" and h.method == "return_credit"
    assert (h.amount, h.paid_on, h.reference, h.supplier_id) == (
        D("12.00"),
        ret.date,
        ret.number,
        supplier.pk,
    )
    assert h.created_by_id == owner.pk and h.voided_at is None
    assert h.entry_key == uuid.uuid5(ret.entry_key, "credit")
    assert ret.credit_total == D("12.00")
    assert not PurchasePayment.objects.filter(supplier_payment=h).exists()  # nothing is placed
    assert sel.supplier_credit_with_cost(supplier.pk) == D("12.00")


def test_numbers_run_on_their_own_sequence(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    first = make_return(owner, supplier, item(lot, 1))
    second = make_return(owner, supplier, item(lot, 1))
    year = today().year
    assert first.number.startswith(f"RET-{year}-") and len(first.number) == len("RET-2026-000001")
    assert int(second.number[-6:]) == int(first.number[-6:]) + 1


def test_two_lots_of_one_product_and_two_products_in_one_return(owner, supplier, variant, variant2):
    _, lot_a = buy(owner, supplier, variant, qty=4, cost="2.00")
    _, lot_b = buy(owner, supplier, variant, qty=4, cost="3.00")
    _, lot_c = buy(owner, supplier, variant2, qty=2, cost="10.00")
    ret = make_return(owner, supplier, item(lot_a, 1), item(lot_b, 2), item(lot_c, 2))
    assert ret.credit_total == D("2.00") + D("6.00") + D("20.00")
    assert [ln.position for ln in ret.lines.order_by("position")] == [0, 1, 2]
    assert StockMovement.objects.filter(kind=MovementKind.SUPPLIER_RETURN).count() == 3
    assert _stock(variant).on_hand == 8 - 3 and _stock(variant2).on_hand == 0


def test_the_whole_lot_can_go_back(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=3)
    make_return(owner, supplier, item(lot, 3))
    lot.refresh_from_db()
    assert lot.qty_left == 0 and _stock(variant).on_hand == 0


def test_a_typed_credit_total_is_kept_even_far_above_the_lines(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 2), credit_total=D("50.00"))  # 6.25 x the lines
    assert ret.credit_total == D("50.00") == header_of(ret).amount
    log = ActivityLog.objects.get(action="stock.return_created")
    assert log.data["credit_total"] == "50.00" and log.data["lines_total"] == "8.00"


def test_an_excl_iva_lot_needs_a_typed_total(owner, supplier, variant, shop_settings):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00", bill_total=D("24.40"))
    assert lot.cost_includes_vat is False
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 2))
    assert "credit_total" in exc.value.errors
    assert not PurchaseReturn.objects.exists()
    lot.refresh_from_db()
    assert lot.qty_left == 5
    ret = make_return(owner, supplier, item(lot, 2), credit_total=D("9.76"))
    assert ret.credit_total == D("9.76")


def test_the_log_keeps_ids_and_totals_but_never_the_note_or_the_credit_note(
    owner, supplier, variant
):
    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 1), credit_ref="SECRET-CN", note="secret note")
    log = ActivityLog.objects.get(action="stock.return_created")
    assert log.object_type == "stock.purchase_return" and log.object_id == str(ret.pk)
    assert "SECRET-CN" not in str(log.data) and "secret note" not in str(log.data)
    assert log.data["lines"][0]["lot_id"] == lot.pk and log.data["qty"] == 1


# ---- refusals -----------------------------------------------------------------------------------


def test_a_lot_of_another_supplier_is_refused(owner, supplier, variant):
    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    _, lot = buy(owner, other, variant)
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1))
    assert "lines" in exc.value.errors
    assert not PurchaseReturn.objects.exists()


def test_a_purchase_without_a_supplier_and_an_adjustment_lot_are_refused(
    owner, supplier, variant, make_lot
):
    anon = receive(owner, (variant, 2, "3.00"))
    adjust = make_lot(variant, 3, source="adjustment")
    for lot in (lot_of(anon, variant), adjust):
        with pytest.raises(ValidationFailed) as exc:
            _try(owner, supplier, item(lot, 1))
        assert "lines" in exc.value.errors
    with pytest.raises(ValidationFailed):  # a lot id that does not exist
        _try(owner, supplier, ReturnLineInput(999_999_999, 1, D("1.00")))


def test_a_voided_purchase_is_refused(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant)
    p.refresh_from_db()
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="entered twice")
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1))
    assert "lines" in exc.value.errors


def test_the_same_lot_twice_is_refused_before_any_lock(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1), item(lot, 1))
    assert "lines.1.lot" in exc.value.errors


def test_more_than_the_lot_holds_is_refused_at_its_line(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    make_return(owner, supplier, item(lot, 4))
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 2))
    assert "lines.0.qty" in exc.value.errors
    lot.refresh_from_db()
    assert lot.qty_left == 1


@pytest.mark.parametrize("qty", [0, -1, 1_000_000])
def test_bad_quantities_are_refused(owner, supplier, variant, qty):
    _, lot = buy(owner, supplier, variant)
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, ReturnLineInput(lot.pk, qty, lot.unit_cost))
    assert "lines.0.qty" in exc.value.errors


def test_no_lines_or_too_many_lines_are_refused(owner, supplier):
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier)
    assert "lines" in exc.value.errors


def test_reserved_units_are_counted_on_the_per_product_sum(owner, supplier, variant):
    _, lot_a = buy(owner, supplier, variant, qty=3, cost="2.00")
    _, lot_b = buy(owner, supplier, variant, qty=3, cost="3.00")
    hold_stock(variant, 3)  # 6 on hand, 3 free
    with pytest.raises(ShortStockError) as exc:  # 2 + 2 from two lots: each line alone would pass
        _try(owner, supplier, item(lot_a, 2), item(lot_b, 2))
    assert exc.value.variant_id == variant.pk and exc.value.available == 3
    assert not PurchaseReturn.objects.exists()
    make_return(owner, supplier, item(lot_a, 2), item(lot_b, 1))  # 3 = exactly the free units
    assert _stock(variant).on_hand == 3 == _stock(variant).reserved


def test_a_stale_rate_is_a_409_and_writes_nothing(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    with pytest.raises(StaleEditError):
        _try(owner, supplier, item(lot, 1, rate="4.50"))
    assert not PurchaseReturn.objects.exists()
    lot.refresh_from_db()
    assert lot.qty_left == 5


def test_a_date_before_the_purchase_or_in_the_future_is_refused(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, date=today())
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1), date=today() - timedelta(days=1))
    assert "date" in exc.value.errors
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1), date=today() + timedelta(days=1))
    assert "date" in exc.value.errors


def test_bad_text_and_totals_are_refused(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1), credit_ref="x" * 61)
    assert "credit_ref" in exc.value.errors
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1), note="x" * 501)
    assert "note" in exc.value.errors
    for bad in (D("0"), D("-1.00"), D("1.005"), D("100000000.00")):
        with pytest.raises(ValidationFailed) as exc:
            _try(owner, supplier, item(lot, 1), credit_total=bad)
        assert "credit_total" in exc.value.errors


def test_a_free_lot_cannot_make_a_zero_credit(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=2, cost="0.00")
    with pytest.raises(ValidationFailed) as exc:
        _try(owner, supplier, item(lot, 1))
    assert "credit_total" in exc.value.errors


def test_floats_and_bad_keys_are_programming_errors(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    with pytest.raises(TypeError):
        _try(owner, supplier, item(lot, 1), credit_total=1.5)
    with pytest.raises(TypeError):
        _try(owner, supplier, item(lot, 1), entry_key="not-a-uuid")


def test_a_missing_supplier_raises_does_not_exist(owner, variant):
    with pytest.raises(Supplier.DoesNotExist):
        receive_return(
            actor=owner,
            entry_key=uuid.uuid4(),
            supplier_id=999_999,
            date=today(),
            lines=[ReturnLineInput(1, 1, D("1.00"))],
        )


# ---- who may do it ------------------------------------------------------------------------------


def test_only_the_owner_makes_a_return(owner, staff, customer, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    for actor in (staff, customer, None):
        with pytest.raises(PermissionDeniedError):
            receive_return(
                actor=actor,
                entry_key=uuid.uuid4(),
                supplier_id=supplier.pk,
                date=today(),
                lines=[item(lot, 1)],
            )
    assert not PurchaseReturn.objects.exists()


def test_an_owner_demoted_while_waiting_is_refused(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    stale = User.objects.get(pk=owner.pk)  # still an owner in memory
    User.objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
    with pytest.raises(PermissionDeniedError):
        receive_return(
            actor=stale,
            entry_key=uuid.uuid4(),
            supplier_id=supplier.pk,
            date=today(),
            lines=[item(lot, 1)],
        )
    assert not PurchaseReturn.objects.exists()
    lot.refresh_from_db()
    assert lot.qty_left == 5


# ---- replay -------------------------------------------------------------------------------------


def test_replay_returns_the_first_return_and_writes_nothing(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    key = uuid.uuid4()
    first = make_return(owner, supplier, item(lot, 2), entry_key=key)
    again, created = _try(owner, supplier, item(lot, 1), entry_key=key, note="different body")
    assert not created and again.pk == first.pk
    lot.refresh_from_db()
    assert lot.qty_left == 3
    assert PurchaseReturn.objects.count() == 1 and SupplierPayment.objects.count() == 1


def test_replay_of_another_users_key_or_another_supplier_is_a_409(
    owner, make_user, supplier, variant
):
    other_owner = make_user("owner2@example.test", "owner")
    _, lot = buy(owner, supplier, variant)
    key = uuid.uuid4()
    make_return(owner, supplier, item(lot, 1), entry_key=key)
    with pytest.raises(DuplicateEntryError):
        receive_return(
            actor=other_owner,
            entry_key=key,
            supplier_id=supplier.pk,
            date=today(),
            lines=[item(lot, 1)],
        )
    other_supplier = Supplier.objects.create(name="Other Srl", created_by=owner)
    with pytest.raises(DuplicateEntryError):
        _try(owner, other_supplier, item(lot, 1), entry_key=key)


# ---- credit is used by the next purchase --------------------------------------------------------


def test_the_next_purchase_of_that_supplier_uses_the_return_credit(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))  # credit 20.00
    nxt = receive(owner, (variant, 3, "4.00"), supplier_id=supplier.pk)  # payable 12.00
    row = PurchasePayment.objects.get(purchase=nxt)
    assert (row.method, row.reference, row.paid_on, row.amount) == (
        "return_credit",
        ret.number,
        ret.date,
        D("12.00"),
    )
    assert row.supplier_payment_id == header_of(ret).pk
    nxt.refresh_from_db()
    assert nxt.pay_state == "paid"
    assert sel.supplier_credit_with_cost(supplier.pk) == D("8.00")


def test_a_purchase_of_another_supplier_does_not_use_it(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    make_return(owner, supplier, item(lot, 2))
    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    p = receive(owner, (variant, 1, "4.00"), supplier_id=other.pk)
    assert not PurchasePayment.objects.filter(purchase=p).exists()


# ---- void_return --------------------------------------------------------------------------------


def test_void_puts_the_units_back_and_voids_the_credit(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5)
    ret = make_return(owner, supplier, item(lot, 2))
    result = void_return(ret.pk, actor=owner, reason="entered by mistake")
    assert result.voided and result.reopened == ()
    lot.refresh_from_db()
    assert lot.qty_left == 5 and _stock(variant).on_hand == 5
    ret.refresh_from_db()
    h = header_of(ret)
    assert ret.voided_at is not None and ret.voided_by_id == owner.pk
    assert ret.void_reason == "entered by mistake"
    assert h.voided_at is not None and h.void_reason == "entered by mistake"
    (line,) = ret.lines.all()
    move = StockMovement.objects.get(purchase_return_line=line, kind=MovementKind.RETURN_VOID)
    assert (move.on_hand_delta, move.damaged_delta, move.lot_id) == (2, 0, lot.pk)
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")
    log = ActivityLog.objects.get(action="stock.return_voided")
    assert log.object_id == str(ret.pk) and log.data["qty"] == 2


def test_void_is_idempotent(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 2))
    assert void_return(ret.pk, actor=owner, reason="first").voided
    again = void_return(ret.pk, actor=owner, reason="second")
    assert not again.voided and again.reopened == ()
    ret.refresh_from_db()
    assert ret.void_reason == "first"
    lot.refresh_from_db()
    assert lot.qty_left == 5
    assert ActivityLog.objects.filter(action="stock.return_voided").count() == 1


def test_void_reopens_the_purchases_that_used_the_credit(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))  # 20.00 credit
    nxt = receive(owner, (variant, 3, "4.00"), supplier_id=supplier.pk)  # 12.00 paid by it
    result = void_return(ret.pk, actor=owner, reason="supplier refused it")
    assert [(r.purchase_id, r.number, r.amount) for r in result.reopened] == [
        (nxt.pk, nxt.number, D("12.00"))
    ]
    nxt.refresh_from_db()
    assert nxt.pay_state == "unpaid"
    row = PurchasePayment.objects.get(purchase=nxt)
    assert row.voided_at is not None and row.void_reason == "Return voided"
    lot.refresh_from_db()
    assert lot.qty_left == 5  # all five are back in the lot


def test_void_needs_the_owner_and_a_reason(owner, staff, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 1))
    with pytest.raises(PermissionDeniedError):
        void_return(ret.pk, actor=staff, reason="not allowed")
    for bad in ("", "  ", "ab", "x" * 301):
        with pytest.raises(ValidationFailed):
            void_return(ret.pk, actor=owner, reason=bad)
    with pytest.raises(PurchaseReturn.DoesNotExist):
        void_return(999_999, actor=owner, reason="no such return")
    ret.refresh_from_db()
    assert ret.voided_at is None


def test_void_is_refused_while_a_refund_needs_the_credit(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))  # 20.00
    r = refund(owner, supplier, "20.00")
    with pytest.raises(LockedError, match="Void the refund first"):
        void_return(ret.pk, actor=owner, reason="entered by mistake")
    lot.refresh_from_db()
    assert lot.qty_left == 0
    from apps.stock.services.refunds import void_refund

    void_refund(r.pk, actor=owner, reason="supplier bounced it")
    assert void_return(ret.pk, actor=owner, reason="entered by mistake").voided


def test_void_is_allowed_when_other_credit_covers_the_refund(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    first = make_return(owner, supplier, item(lot, 2))  # 8.00
    make_return(owner, supplier, item(lot, 2))  # 8.00
    refund(owner, supplier, "8.00")
    assert void_return(first.pk, actor=owner, reason="entered by mistake").voided
    assert sel.supplier_credit_with_cost(supplier.pk) == D("0.00")


# ---- a voided return stops blocking the purchase ------------------------------------------------


def test_a_live_return_blocks_the_purchase_void_and_a_voided_one_does_not(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=5)
    ret = make_return(owner, supplier, item(lot, 2))
    p.refresh_from_db()
    with pytest.raises(LockedError):
        void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="entered twice")
    assert purchase_sel.used_line_ids(p.pk) == {lot.purchase_line_id}
    void_return(ret.pk, actor=owner, reason="entered by mistake")
    assert purchase_sel.used_line_ids(p.pk) == set()
    p.refresh_from_db()
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="entered twice")
    p.refresh_from_db()
    assert p.voided_at is not None


def test_a_voided_return_lets_the_purchase_be_edited_freely_again(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=5)
    ret = make_return(owner, supplier, item(lot, 2))
    (ln,) = post_lines(p)
    with pytest.raises(LockedError):  # a live return: the line stays
        update_purchase(
            p.pk,
            actor=owner,
            **edit_kwargs(p, lines=[LineEdit(ln.line_id, ln.variant_id, 5, ln.unit_cost, True)]),
        )
    void_return(ret.pk, actor=owner, reason="entered by mistake")
    (ln,) = post_lines(p)
    p.refresh_from_db()
    update_purchase(
        p.pk,
        actor=owner,
        **edit_kwargs(p, date=today() - timedelta(days=1)),
    )
    p.refresh_from_db()
    assert p.date == today() - timedelta(days=1)


def test_a_purchase_that_a_return_took_from_cannot_be_used_up_by_a_stale_view(
    owner, supplier, variant
):
    """AC11: returned units count as used."""
    p, lot = buy(owner, supplier, variant, qty=5)
    make_return(owner, supplier, item(lot, 2))
    (ln,) = post_lines(p)
    # the quantity can go down only to what is used (2 returned)
    with pytest.raises(ValidationFailed) as exc:
        update_purchase(
            p.pk,
            actor=owner,
            **edit_kwargs(p, lines=[LineEdit(ln.line_id, ln.variant_id, 1, ln.unit_cost)]),
        )
    assert "lines.0.qty" in exc.value.errors
    p.refresh_from_db()
    (ln,) = post_lines(p)
    update_purchase(
        p.pk,
        actor=owner,
        **edit_kwargs(p, lines=[LineEdit(ln.line_id, ln.variant_id, 2, ln.unit_cost)]),
    )
    lot.refresh_from_db()
    assert (lot.qty_in, lot.qty_left) == (2, 0)
    # no date change while the return holds the lot
    p.refresh_from_db()
    with pytest.raises(LockedError):
        update_purchase(p.pk, actor=owner, **edit_kwargs(p, date=today() - timedelta(days=1)))


def test_a_rate_change_on_a_returned_line_leaves_the_return_alone(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 2))
    (ln,) = post_lines(p)
    update_purchase(
        p.pk,
        actor=owner,
        **edit_kwargs(p, lines=[LineEdit(ln.line_id, ln.variant_id, 5, D("6.00"))]),
    )
    lot.refresh_from_db()
    assert lot.unit_cost == D("6.00")
    (rline,) = ret.lines.all()
    assert rline.unit_cost == D("4.00")
    assert header_of(ret).amount == D("8.00")


# ---- the supplier of a returned purchase stays --------------------------------------------------


def test_the_supplier_of_a_returned_purchase_cannot_change(owner, supplier, variant):
    p, lot = buy(owner, supplier, variant, qty=5)
    ret = make_return(owner, supplier, item(lot, 1))
    other = Supplier.objects.create(name="Other Srl", created_by=owner)
    for new in (other.pk, None):
        with pytest.raises(ValidationFailed) as exc:
            update_purchase(p.pk, actor=owner, **edit_kwargs(p, supplier_id=new))
        assert "supplier" in exc.value.errors
    p.refresh_from_db()
    assert p.supplier_id == supplier.pk
    # the database refuses it as well, whatever the service does
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cur:
        cur.execute("UPDATE stock_purchase SET supplier_id = %s WHERE id = %s", [other.pk, p.pk])
    void_return(ret.pk, actor=owner, reason="entered by mistake")
    update_purchase(p.pk, actor=owner, **edit_kwargs(p, supplier_id=other.pk))
    p.refresh_from_db()
    assert p.supplier_id == other.pk


# ---- supplier payments and a return's credit ----------------------------------------------------


def test_a_return_credit_header_cannot_be_voided_as_a_payment(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant)
    ret = make_return(owner, supplier, item(lot, 1))
    with pytest.raises(LockedError, match="void the return"):
        void_supplier_payment(header_of(ret).pk, actor=owner, reason="by mistake")
    assert header_of(ret).voided_at is None


def test_a_payment_header_cannot_be_voided_when_a_refund_needs_its_credit(owner, supplier, variant):
    from .test_supplier_payments import _pay

    header, _ = _pay(owner, supplier, "15.00")  # credit 15.00
    refund(owner, supplier, "10.00")
    with pytest.raises(LockedError, match="Void the refund first"):
        void_supplier_payment(header.pk, actor=owner, reason="entered twice")
    refund(owner, supplier, "5.00")
    _, lot = buy(owner, supplier, variant)
    make_return(owner, supplier, item(lot, 5))  # +20.00 credit from the return
    # now the refunds (15.00) are covered by the return credit alone
    assert void_supplier_payment(header.pk, actor=owner, reason="entered twice").voided


def test_trimming_a_return_credit_allocation_keeps_its_header_fields(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))  # 20.00
    nxt = receive(owner, (variant, 5, "4.00"), supplier_id=supplier.pk)  # uses all 20.00
    (ln,) = post_lines(nxt)
    update_purchase(
        nxt.pk,
        actor=owner,
        **edit_kwargs(nxt, lines=[LineEdit(ln.line_id, ln.variant_id, 3, ln.unit_cost)]),
    )  # payable 12.00: 8.00 goes back to credit
    live = PurchasePayment.objects.get(purchase=nxt, voided_at__isnull=True)
    assert (live.amount, live.method, live.reference, live.paid_on) == (
        D("12.00"),
        "return_credit",
        ret.number,
        ret.date,
    )
    assert sel.supplier_credit_with_cost(supplier.pk) == D("8.00")


# ---- selectors that read returns ----------------------------------------------------------------


def test_history_and_allocations_know_the_return(owner, supplier, variant):
    _, lot = buy(owner, supplier, variant, qty=5, cost="4.00")
    ret = make_return(owner, supplier, item(lot, 5))
    nxt = receive(owner, (variant, 1, "4.00"), supplier_id=supplier.pk)
    (entry,) = [e for e in sel.supplier_history_with_cost(supplier.pk) if e["kind"] == "supplier"]
    assert (entry["origin"], entry["return_id"], entry["return_number"]) == (
        "return",
        ret.pk,
        ret.number,
    )
    assert entry["method_label"] == str(SupplierPayMethod.RETURN_CREDIT.label)
    assert entry["credit_now"] == D("16.00")
    (alloc,) = sel.purchase_allocations_with_cost(nxt.pk)
    assert (alloc["origin"], alloc["return_id"], alloc["return_number"]) == (
        "return",
        ret.pk,
        ret.number,
    )
    one = sel.supplier_payment_with_cost(supplier.pk, header_of(ret).pk)
    assert one is not None and one["return_number"] == ret.number and one["origin"] == "return"


def test_query_counts_are_pinned(owner, supplier, variant, django_assert_num_queries):
    _, lot_a = buy(owner, supplier, variant, qty=5, cost="4.00")
    _, lot_b = buy(owner, supplier, variant, qty=5, cost="5.00")
    lines = [item(lot_a, 1), item(lot_b, 1)]
    key = uuid.uuid4()
    # lookups and locks first (replay, supplier, owner, lot owners, purchases, stock, lots), then
    # the header, the credit header and per line: insert, two counter updates, refreshes, movement
    with django_assert_num_queries(31):
        make_return(owner, supplier, *lines, entry_key=key)
    with django_assert_num_queries(1):  # a replay is one lookup
        receive_return(
            actor=owner, entry_key=key, supplier_id=supplier.pk, date=today(), lines=lines
        )
    with django_assert_num_queries(5):  # net credit is one statement
        sel.supplier_credit_with_cost(supplier.pk)
        sel.supplier_credit_with_cost(supplier.pk, excluding_header=1)
        sel.live_refunds_with_cost(supplier.pk)
        sel.credit_parts_with_cost(supplier.pk)
        sel.has_live_return(1)
