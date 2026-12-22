"""plan-021 R1a: the data layer of purchase returns, supplier refunds and return credit (migration
0011). Every row is built directly (no return services exist yet): each CHECK and each trigger is
exercised with raw ORM / SQL writes. Deferred triggers are fired with `SET CONSTRAINTS ALL
IMMEDIATE` inside a savepoint, as the plan-020 guard tests do."""

import re
import uuid
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import F
from django.utils import timezone

from apps.stock import checks
from apps.stock.models import (
    CASH_PAY_CHOICES,
    CASH_PAY_METHODS,
    LotSource,
    MovementKind,
    Purchase,
    PurchasePayment,
    PurchaseReturn,
    PurchaseReturnLine,
    StockLot,
    StockMovement,
    Supplier,
    SupplierPayment,
    SupplierPayMethod,
    SupplierRefund,
    VariantStock,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

D = Decimal


class Rollback(Exception):
    pass


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def refused(action, match: str | None = None) -> None:
    """The write is refused at once (CHECK, BEFORE trigger) and leaves nothing behind."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        action()


def commit_fails(action, match: str | None = None) -> None:
    """Run `action` in a savepoint, fire the deferred triggers (what COMMIT does), expect them to
    raise."""
    try:
        with pytest.raises(IntegrityError, match=match), transaction.atomic():
            action()
            sql("SET CONSTRAINTS ALL IMMEDIATE")
    finally:
        sql("SET CONSTRAINTS ALL DEFERRED")


def commit_ok(action) -> None:
    try:
        with transaction.atomic():
            action()
            sql("SET CONSTRAINTS ALL IMMEDIATE")
    finally:
        sql("SET CONSTRAINTS ALL DEFERRED")


def corrupted(
    statement: str, check, params: list | None = None, *, table: str = "", trigger: str = ""
) -> list[str]:
    """Corrupt inside a savepoint (the deferred triggers never fire), run `check`, roll back.
    `table` / `trigger` name a void-only trigger to switch off first (rolled back with the rest)."""
    out: list[str] = []
    try:
        with transaction.atomic():
            if trigger:
                sql("SET CONSTRAINTS ALL IMMEDIATE")  # no pending events: ALTER needs that
                sql(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
                sql("SET CONSTRAINTS ALL DEFERRED")
            sql(statement, params)
            out = check()
            raise Rollback
    except Rollback:
        pass
    return out


def today():
    return timezone.localdate()


def new_return(owner, supplier, *, total="10.00", day=None, **over) -> PurchaseReturn:
    ret = PurchaseReturn.objects.create(
        supplier=supplier,
        date=day or today(),
        credit_total=D(total),
        entry_key=uuid.uuid4(),
        created_by=owner,
        **over,
    )
    ret.refresh_from_db()
    return ret


def new_header(owner, ret, **over) -> SupplierPayment:
    fields = {
        "supplier": ret.supplier,
        "paid_on": ret.date,
        "method": SupplierPayMethod.RETURN_CREDIT,
        "amount": ret.credit_total,
        "reference": ret.number,
        "origin": "return",
        "purchase_return": ret,
        "entry_key": uuid.uuid4(),
        "created_by": owner,
        **over,
    }
    return SupplierPayment.objects.create(**fields)


def _units(line: PurchaseReturnLine, kind: str, delta: int) -> None:
    """Move the units of a return line the way the services do: both counters and one movement."""
    StockLot.objects.filter(pk=line.lot_id).update(qty_left=F("qty_left") + delta)
    VariantStock.objects.filter(variant_id=line.variant_id).update(on_hand=F("on_hand") + delta)
    StockMovement.objects.create(
        variant_id=line.variant_id,
        kind=kind,
        on_hand_delta=delta,
        damaged_delta=0,
        lot_id=line.lot_id,
        purchase_return_line=line,
        batch=uuid.uuid4(),
    )


def new_line(ret, lot, qty=1, *, move=True, **over) -> PurchaseReturnLine:
    """A return line and, unless `move` is off, the supplier_return movement taking its units."""
    fields = {
        "purchase_return": ret,
        "lot": lot,
        "variant": lot.variant,
        "qty": qty,
        "unit_cost": lot.unit_cost,
        "cost_includes_vat": lot.cost_includes_vat,
        **over,
    }
    line = PurchaseReturnLine.objects.create(**fields)
    if move:
        _units(line, MovementKind.SUPPLIER_RETURN, -line.qty)
    return line


def full_return(owner, supplier, lot, *, qty=1, total="10.00", day=None):
    ret = new_return(owner, supplier, total=total, day=day)
    return ret, new_header(owner, ret), new_line(ret, lot, qty)


def void_both(owner, ret, header) -> None:
    """Void a return and its header the way a service will (one transaction)."""
    now = timezone.now()
    SupplierPayment.objects.filter(pk=header.pk).update(
        voided_at=now, voided_by=owner, void_reason="x"
    )
    PurchaseReturn.objects.filter(pk=ret.pk).update(voided_at=now, voided_by=owner, void_reason="x")
    for line in PurchaseReturnLine.objects.filter(purchase_return=ret):
        _units(line, MovementKind.RETURN_VOID, line.qty)


def new_refund(owner, supplier, amount="5.00", **over) -> SupplierRefund:
    fields = {
        "supplier": supplier,
        "paid_on": today(),
        "method": "cash",
        "amount": D(amount),
        "entry_key": uuid.uuid4(),
        "created_by": owner,
        **over,
    }
    return SupplierRefund.objects.create(**fields)


def allocate(owner, header, purchase, amount) -> PurchasePayment:
    return PurchasePayment.objects.create(
        purchase=purchase,
        paid_on=header.paid_on,
        method=header.method,
        reference=header.reference,
        amount=D(amount),
        supplier_payment=header,
        entry_key=uuid.uuid4(),
        created_by=owner,
    )


@pytest.fixture
def lot(variant, supplier, make_lot):
    return make_lot(variant, 5, "4.00", supplier=supplier)


@pytest.fixture
def ret_live(owner, supplier, variant2, make_lot):
    """A complete live return (header and one line on a seed lot) to add lines to."""
    seed = make_lot(variant2, 1, "2.00", supplier=supplier)
    return full_return(owner, supplier, seed, total="2.00")[0]


@pytest.fixture
def other_supplier(owner) -> Supplier:
    return Supplier.objects.create(name="Altro Srl", created_by=owner)


# ---- 1. enums and constants -----------------------------------------------------------------


def test_cash_methods_exclude_return_credit():
    assert set(CASH_PAY_METHODS) == {"cash", "bank_transfer", "card", "cheque", "other"}
    assert [v for v, _ in CASH_PAY_CHOICES] == list(CASH_PAY_METHODS)
    assert SupplierPayMethod.RETURN_CREDIT.value == "return_credit"
    assert "return_credit" in SupplierPayMethod.values


def test_check_method_accepts_only_cash_types():
    from apps.stock.errors import ValidationFailed
    from apps.stock.services.pay_state import check_method

    for m in CASH_PAY_METHODS:
        assert check_method(m) == m
    for bad in ("return_credit", "", "bogus"):
        with pytest.raises(ValidationFailed):
            check_method(bad)


# ---- 2. numbering ---------------------------------------------------------------------------


def test_return_numbers_come_from_their_own_sequence(owner, supplier, variant, make_lot):
    lot1 = make_lot(variant, 1, supplier=supplier)
    lot2 = make_lot(variant, 1, supplier=supplier)
    first, _h1, _l1 = full_return(owner, supplier, lot1)
    second, _h2, _l2 = full_return(owner, supplier, lot2)
    assert re.fullmatch(r"RET-\d{4}-\d{6,}", first.number)
    assert int(second.number.rsplit("-", 1)[1]) == int(first.number.rsplit("-", 1)[1]) + 1
    # purchases keep their own ACQ sequence: making returns does not move it
    numbers = list(Purchase.objects.order_by("id").values_list("number", flat=True))
    assert all(n.startswith("ACQ-") for n in numbers)
    assert int(numbers[1].rsplit("-", 1)[1]) == int(numbers[0].rsplit("-", 1)[1]) + 1


def test_the_number_is_zero_padded_and_the_function_is_the_only_default():
    with connection.cursor() as cur:
        cur.execute(
            "SELECT stock_purchasereturn_format_number(42, '2026-12-22 10:00+01'::timestamptz),"
            " stock_purchasereturn_format_number(1234567, '2027-01-01 00:30+01'::timestamptz)"
        )
        assert cur.fetchone() == ("RET-2026-000042", "RET-2027-1234567")


# ---- 3. table CHECKs ------------------------------------------------------------------------


@pytest.mark.parametrize("total", ["0", "-1", "100000000"])
def test_return_total_range(owner, supplier, total):
    refused(lambda: new_return(owner, supplier, total=total), "stk_pret_total_range")


def test_return_void_pair_and_reason(owner, supplier):
    refused(
        lambda: new_return(owner, supplier, voided_at=timezone.now()),
        "stk_pret_void_pair",
    )
    refused(
        lambda: new_return(owner, supplier, voided_at=timezone.now(), voided_by=owner),
        "stk_pret_void_reason",
    )


def test_return_line_checks(owner, supplier, lot):
    ret, _h, _l = full_return(owner, supplier, lot)
    refused(lambda: new_line(ret, lot, 0), "stk_pretline_qty_range|stk_pretline_one_lot")
    refused(lambda: new_line(ret, lot, 100_000), "stk_pretline_qty_range")
    refused(lambda: new_line(ret, lot, 1), "stk_pretline_one_lot")  # the same lot twice
    refused(
        lambda: new_line(ret, lot, 1, unit_cost=D("100000.00")),
        "stk_pretline_cost_range|rate",
    )


@pytest.mark.parametrize("amount", ["0", "-5", "100000000"])
def test_refund_amount_range(owner, supplier, amount):
    refused(lambda: new_refund(owner, supplier, amount), "stk_srefund_amount_range")


@pytest.mark.parametrize("method", ["return_credit", "", "bogus"])
def test_refund_method_is_a_cash_type(owner, supplier, method):
    refused(lambda: new_refund(owner, supplier, method=method), "stk_srefund_method")


def test_refund_void_pair_and_reason(owner, supplier):
    refused(lambda: new_refund(owner, supplier, voided_at=timezone.now()), "stk_srefund_void_pair")
    refused(
        lambda: new_refund(owner, supplier, voided_at=timezone.now(), voided_by=owner),
        "stk_srefund_void_reason",
    )


# ---- 4. header method / origin CHECKs --------------------------------------------------------


def _header(owner, supplier, **over):
    fields = {
        "supplier": supplier,
        "paid_on": today(),
        "method": "cash",
        "amount": D("5.00"),
        "origin": "payment",
        "entry_key": uuid.uuid4(),
        "created_by": owner,
        **over,
    }
    return SupplierPayment.objects.create(**fields)


def test_header_method_and_origin_pair(owner, supplier, lot):
    ret = new_return(owner, supplier)
    # a return header must be return_credit, and only a return header may be
    refused(lambda: new_header(owner, ret, method="cash"), "stk_spay_method")
    refused(lambda: _header(owner, supplier, method="return_credit"), "stk_spay_method")
    refused(
        lambda: _header(
            owner,
            supplier,
            method="return_credit",
            origin="overpaid",
            source_purchase=lot.purchase_line.purchase,
        ),
        "stk_spay_method",
    )
    refused(lambda: _header(owner, supplier, method="bogus"), "stk_spay_method")
    # ordinary headers still accept every cash type
    for m in CASH_PAY_METHODS:
        _header(owner, supplier, method=m)
    new_header(owner, ret)
    new_line(ret, lot)


def test_header_origin_links(owner, supplier, lot):
    ret = new_return(owner, supplier)
    purchase = lot.purchase_line.purchase
    # return: the return is set, the source purchase is not
    refused(lambda: new_header(owner, ret, purchase_return=None), "stk_spay_origin")
    refused(lambda: new_header(owner, ret, source_purchase=purchase), "stk_spay_origin")
    # payment and overpaid never carry a return
    refused(lambda: _header(owner, supplier, purchase_return=ret), "stk_spay_origin")
    refused(
        lambda: _header(
            owner, supplier, origin="overpaid", source_purchase=purchase, purchase_return=ret
        ),
        "stk_spay_origin",
    )
    refused(lambda: _header(owner, supplier, origin="overpaid"), "stk_spay_origin")
    refused(lambda: _header(owner, supplier, origin="bogus"), "stk_spay_origin")
    _header(owner, supplier, origin="overpaid", source_purchase=purchase)
    new_header(owner, ret)
    new_line(ret, lot)


def test_a_return_has_one_credit_header(owner, supplier, lot):
    ret, _h, _l = full_return(owner, supplier, lot)
    refused(lambda: new_header(owner, ret))  # OneToOne


def test_allocation_method_check(owner, supplier, lot):
    purchase = lot.purchase_line.purchase
    _ret, header, _l = full_return(owner, supplier, lot, total="10.00")
    # a free-standing "return credit" payment row is refused
    refused(
        lambda: PurchasePayment.objects.create(
            purchase=purchase,
            paid_on=today(),
            method="return_credit",
            amount=D("1.00"),
            entry_key=uuid.uuid4(),
            created_by=owner,
        ),
        "stk_ppay_method",
    )
    refused(
        lambda: PurchasePayment.objects.create(
            purchase=purchase,
            paid_on=today(),
            method="bogus",
            amount=D("1.00"),
            entry_key=uuid.uuid4(),
            created_by=owner,
        ),
        "stk_ppay_method",
    )
    # the allocation of a return header carries the header's type, date and RET reference
    commit_ok(lambda: allocate(owner, header, purchase, "4.00"))
    assert PurchasePayment.objects.filter(supplier_payment=header, method="return_credit").exists()


# ---- 5. movement shapes ----------------------------------------------------------------------


def _move(kind, lot, on_hand, damaged=0, **over):
    return StockMovement.objects.create(
        variant=lot.variant,
        kind=kind,
        on_hand_delta=on_hand,
        damaged_delta=damaged,
        lot=lot,
        batch=uuid.uuid4(),
        **over,
    )


def test_supplier_return_and_return_void_shapes(owner, supplier, lot):
    _ret, _h, line = full_return(owner, supplier, lot)

    def both_shapes():
        _move(MovementKind.SUPPLIER_RETURN, lot, -2, purchase_return_line=line)
        _move(MovementKind.RETURN_VOID, lot, 2, purchase_return_line=line)
        raise Rollback  # the extra rows are only shape probes: keep them out of the commit check

    with pytest.raises(Rollback), transaction.atomic():
        both_shapes()


def test_return_movements_point_at_their_line_only(owner, supplier, lot):
    from apps.stock.models import SupplierCredit

    _ret, _h, line = full_return(owner, supplier, lot)
    note = SupplierCredit.objects.create(supplier=supplier, amount=D("1.00"))
    # refused by the CHECK at once; the dangling ids never reach the deferred FK check
    for kind, qty in ((MovementKind.SUPPLIER_RETURN, -1), (MovementKind.RETURN_VOID, 1)):
        for extra in (
            {"purchase_line_id": lot.purchase_line_id},
            {"damaged_lot_id": 1},
            {"order_line_id": 1},
        ):
            refused(
                lambda kind=kind, qty=qty, extra=extra: _move(
                    kind, lot, qty, purchase_return_line=line, **extra
                ),
                "stk_move_shape",
            )
    refused(
        lambda: _move(
            MovementKind.RETURN_VOID, lot, 1, purchase_return_line=line, supplier_credit=note
        ),
        "stk_move_shape",
    )


def test_supplier_return_shape_needs_the_line_or_the_old_credit(owner, supplier, lot):
    _ret, _h, line = full_return(owner, supplier, lot)
    from apps.stock.models import SupplierCredit

    note = SupplierCredit.objects.create(supplier=supplier, amount=D("1.00"))
    # the old shape (a credit note, no line) still holds
    _move(MovementKind.SUPPLIER_RETURN, lot, -1, supplier_credit=note)
    # neither
    refused(lambda: _move(MovementKind.SUPPLIER_RETURN, lot, -1), "stk_move_shape")
    # both
    refused(
        lambda: _move(
            MovementKind.SUPPLIER_RETURN, lot, -1, supplier_credit=note, purchase_return_line=line
        ),
        "stk_move_shape",
    )
    # the line shape takes units out of a lot only
    refused(
        lambda: _move(MovementKind.SUPPLIER_RETURN, lot, 1, purchase_return_line=line),
        "stk_move_shape",
    )
    refused(
        lambda: _move(MovementKind.SUPPLIER_RETURN, lot, -1, damaged=1, purchase_return_line=line),
        "stk_move_shape",
    )
    refused(
        lambda: StockMovement.objects.create(
            variant=lot.variant,
            kind=MovementKind.SUPPLIER_RETURN,
            on_hand_delta=-1,
            damaged_delta=0,
            batch=uuid.uuid4(),
            purchase_return_line=line,
        ),
        "stk_move_shape",
    )  # no lot


def test_return_void_shape(owner, supplier, lot):
    _ret, _h, line = full_return(owner, supplier, lot)
    refused(lambda: _move(MovementKind.RETURN_VOID, lot, -1, purchase_return_line=line))
    refused(lambda: _move(MovementKind.RETURN_VOID, lot, 0, purchase_return_line=line))
    refused(lambda: _move(MovementKind.RETURN_VOID, lot, 1, damaged=1, purchase_return_line=line))
    refused(lambda: _move(MovementKind.RETURN_VOID, lot, 1), "stk_move_shape")  # no line


def test_every_other_kind_has_no_return_line(owner, supplier, lot):
    _ret, _h, line = full_return(owner, supplier, lot)
    refused(
        lambda: _move(MovementKind.ADJUST_IN, lot, 1, purchase_return_line=line),
        "stk_move_shape",
    )
    refused(
        lambda: _move(MovementKind.ADJUST_OUT, lot, -1, purchase_return_line=line),
        "stk_move_shape",
    )
    refused(
        lambda: _move(
            MovementKind.PURCHASE_IN,
            lot,
            1,
            purchase_line=lot.purchase_line,
            purchase_return_line=line,
        ),
        "stk_move_shape",
    )


# ---- 6. the insert guard on return lines ------------------------------------------------------


def test_line_guard_accepts_a_matching_lot(lot, ret_live):
    new_line(ret_live, lot, 3)
    commit_ok(lambda: None)


def test_line_guard_refuses_another_suppliers_lot(
    owner, supplier, other_supplier, variant, make_lot, ret_live
):
    theirs = make_lot(variant, 3, supplier=other_supplier)
    refused(lambda: new_line(ret_live, theirs), "live purchase of the return supplier")
    # a lot of a purchase without a supplier is nobody's
    loose = make_lot(variant, 3)
    refused(lambda: new_line(ret_live, loose), "live purchase of the return supplier")


def test_line_guard_refuses_an_adjustment_lot(owner, supplier, variant, make_lot, ret_live):
    adj = make_lot(variant, 3, source=LotSource.ADJUSTMENT)
    refused(lambda: new_line(ret_live, adj), "live purchase lot")


def test_line_guard_refuses_a_voided_purchase(owner, supplier, lot, ret_live):
    Purchase.objects.filter(pk=lot.purchase_line.purchase_id).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="x"
    )
    refused(lambda: new_line(ret_live, lot), "live purchase of the return supplier")


def test_line_guard_refuses_a_voided_lot(owner, supplier, variant, make_lot, ret_live):
    dead = make_lot(variant, 2, supplier=supplier)
    sql("UPDATE stock_stocklot SET voided_at = now(), qty_left = 0 WHERE id = %s", [dead.pk])
    sql("UPDATE stock_variantstock SET on_hand = on_hand - 2 WHERE variant_id = %s", [variant.pk])
    refused(lambda: new_line(ret_live, dead), "live purchase lot")


def test_line_guard_refuses_a_wrong_variant_rate_or_vat_mode(
    owner, supplier, variant2, lot, ret_live
):
    refused(lambda: new_line(ret_live, lot, variant=variant2), "variant, rate and IVA mode")
    refused(lambda: new_line(ret_live, lot, unit_cost=D("3.99")), "variant, rate and IVA mode")
    refused(
        lambda: new_line(ret_live, lot, cost_includes_vat=not lot.cost_includes_vat),
        "variant, rate and IVA mode",
    )


def test_line_guard_refuses_a_voided_return(owner, supplier, lot, variant, make_lot):
    ret, header, _line = full_return(owner, supplier, lot)
    void_both(owner, ret, header)
    second = make_lot(variant, 2, supplier=supplier)
    refused(lambda: new_line(ret, second), "live purchase return")


# ---- 7. append-only lines, void-only returns and refunds --------------------------------------


def test_return_lines_are_append_only(owner, supplier, lot):
    _ret, _h, line = full_return(owner, supplier, lot)
    refused(
        lambda: sql("UPDATE stock_purchasereturnline SET qty = 2 WHERE id = %s", [line.pk]),
        "append-only",
    )
    refused(
        lambda: sql("DELETE FROM stock_purchasereturnline WHERE id = %s", [line.pk]),
        "append-only",
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        PurchaseReturnLine.objects.filter(pk=line.pk).update(position=3)


@pytest.mark.parametrize(
    "column, value",
    [
        ("note", "'changed'"),
        ("credit_total", "99"),
        ("number", "'RET-2026-999999'"),
        ("date", "'2020-01-01'"),
        ("supplier_id", "{other}"),
        ("credit_ref", "'x'"),
        ("entry_key", "gen_random_uuid()"),
    ],
)
def test_a_return_can_only_be_voided(owner, supplier, other_supplier, lot, column, value):
    ret, _h, _l = full_return(owner, supplier, lot)
    value = value.format(other=other_supplier.pk)
    refused(
        lambda: sql(
            f"UPDATE stock_purchasereturn SET {column} = {value} WHERE id = %s",  # noqa: S608
            [ret.pk],
        ),
        "can only be voided",
    )


def test_a_return_is_voided_once_and_never_deleted(owner, supplier, lot):
    ret, header, _l = full_return(owner, supplier, lot)
    refused(
        lambda: sql("DELETE FROM stock_purchasereturn WHERE id = %s", [ret.pk]), "never deleted"
    )
    void_both(owner, ret, header)
    assert PurchaseReturn.objects.get(pk=ret.pk).voided_at is not None
    refused(
        lambda: sql(
            "UPDATE stock_purchasereturn SET void_reason = 'again' WHERE id = %s", [ret.pk]
        ),
        "voided purchase return cannot change",
    )
    refused(
        lambda: sql("UPDATE stock_purchasereturn SET voided_at = NULL WHERE id = %s", [ret.pk]),
        "voided purchase return cannot change",
    )


def test_a_refund_can_only_be_voided_once_and_never_deleted(owner, supplier, lot):
    full_return(owner, supplier, lot, total="20.00")
    refund = new_refund(owner, supplier, "5.00")
    for column, value in (("amount", "6"), ("method", "'card'"), ("reference", "'x'")):
        refused(
            lambda c=column, v=value: sql(
                f"UPDATE stock_supplierrefund SET {c} = {v} WHERE id = %s",  # noqa: S608
                [refund.pk],
            ),
            "can only be voided",
        )
    refused(lambda: sql("DELETE FROM stock_supplierrefund WHERE id = %s", [refund.pk]), "deleted")
    SupplierRefund.objects.filter(pk=refund.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="mistake"
    )
    refused(
        lambda: sql("UPDATE stock_supplierrefund SET void_reason = 'x' WHERE id = %s", [refund.pk]),
        "voided supplier refund cannot change",
    )


# ---- 8. deferred check of a return -----------------------------------------------------------


def _bare_return(owner, supplier, lot, *, header=None, line=True, **ret_over):
    """A return with its parts; `header` is a dict of overrides, None = no header."""

    def run():
        ret = new_return(owner, supplier, **ret_over)
        if header is not None:
            new_header(owner, ret, **header)
        if line:
            new_line(ret, lot)

    return run


def test_a_complete_return_passes_the_commit_check(owner, supplier, lot):
    commit_ok(_bare_return(owner, supplier, lot, header={}))


def test_a_return_without_a_header_fails_at_commit(owner, supplier, lot):
    commit_fails(_bare_return(owner, supplier, lot), "credit headers")


def test_a_return_without_a_line_fails_at_commit(owner, supplier, lot):
    commit_fails(_bare_return(owner, supplier, lot, header={}, line=False), "no lines")


@pytest.mark.parametrize(
    "over",
    [
        {"amount": D("9.99")},
        {"paid_on": today().replace(year=today().year - 1)},
        {"reference": "RET-0000-000000"},
        {"voided_at": timezone.now(), "voided_by": "owner", "void_reason": "x"},
    ],
    ids=["amount", "date", "reference", "voided"],
)
def test_a_header_that_does_not_match_fails_at_commit(owner, supplier, lot, over):
    over = {k: (owner if v == "owner" else v) for k, v in over.items()}
    commit_fails(_bare_return(owner, supplier, lot, header=over), "credit header does not match")


def test_a_header_of_another_supplier_fails_at_commit(owner, supplier, other_supplier, lot):
    commit_fails(
        _bare_return(owner, supplier, lot, header={"supplier": other_supplier}),
        "credit header does not match",
    )


def test_voiding_only_one_half_fails_at_commit(owner, supplier, lot):
    ret, header, _l = full_return(owner, supplier, lot)
    commit_fails(
        lambda: PurchaseReturn.objects.filter(pk=ret.pk).update(
            voided_at=timezone.now(), voided_by=owner, void_reason="x"
        ),
        "credit header does not match",
    )
    commit_fails(
        lambda: SupplierPayment.objects.filter(pk=header.pk).update(
            voided_at=timezone.now(), voided_by=owner, void_reason="x"
        ),
        "credit header does not match",
    )
    commit_ok(lambda: void_both(owner, ret, header))


def test_a_second_line_on_a_live_return_is_allowed(owner, supplier, variant, lot, make_lot):
    ret, _h, _l = full_return(owner, supplier, lot)
    second = make_lot(variant, 2, "6.00", supplier=supplier)
    commit_ok(lambda: new_line(ret, second))
    assert PurchaseReturn.objects.get(pk=ret.pk).lines.count() == 2


def _return_with(owner, supplier, lot, *, qty=1, **line_over):
    """An action: a return, its header and one line (no movement unless asked through the test)."""

    def run():
        ret = new_return(owner, supplier)
        new_header(owner, ret)
        return ret, new_line(ret, lot, qty, move=False, **line_over)

    return run


def test_a_raw_line_without_its_movement_fails_at_commit(owner, supplier, lot):
    commit_fails(_return_with(owner, supplier, lot), "does not match its stock movements")
    commit_ok(lambda: full_return(owner, supplier, lot))


def test_a_raw_line_added_to_a_committed_return_fails_at_commit(
    owner, supplier, variant, lot, make_lot
):
    ret, _h, _l = full_return(owner, supplier, lot)
    second = make_lot(variant, 2, "6.00", supplier=supplier)
    commit_fails(lambda: new_line(ret, second, move=False), "does not match its stock movements")


def test_a_movement_with_the_wrong_quantity_fails_at_commit(owner, supplier, lot):
    def short():
        _ret, line = _return_with(owner, supplier, lot, qty=3)()
        _units(line, MovementKind.SUPPLIER_RETURN, -2)

    commit_fails(short, "does not match its stock movements")


def test_a_movement_on_another_lot_or_variant_fails_at_commit(
    owner, supplier, variant, variant2, lot, make_lot
):
    other_lot = make_lot(variant, 2, "6.00", supplier=supplier)

    def wrong_lot():
        _ret, line = _return_with(owner, supplier, lot)()
        _move(MovementKind.SUPPLIER_RETURN, other_lot, -1, purchase_return_line=line)

    commit_fails(wrong_lot, "does not match its stock movements")

    def wrong_variant():
        _ret, line = _return_with(owner, supplier, lot)()
        StockMovement.objects.create(
            variant=variant2,
            kind=MovementKind.SUPPLIER_RETURN,
            on_hand_delta=-1,
            damaged_delta=0,
            lot=lot,
            purchase_return_line=line,
            batch=uuid.uuid4(),
        )

    commit_fails(wrong_variant, "does not match its stock movements")


def test_a_late_movement_on_a_committed_return_is_checked_too(owner, supplier, lot):
    _ret, _h, line = full_return(owner, supplier, lot)
    # the line was fine; a second take on it breaks the sum, and the movement itself fires the check
    commit_fails(
        lambda: _move(MovementKind.SUPPLIER_RETURN, lot, -1, purchase_return_line=line),
        "does not match its stock movements",
    )


def test_a_voided_return_needs_its_return_void_movement(owner, supplier, lot):
    ret, header, _l = full_return(owner, supplier, lot)

    def void_without_movement():
        now = timezone.now()
        SupplierPayment.objects.filter(pk=header.pk).update(
            voided_at=now, voided_by=owner, void_reason="x"
        )
        PurchaseReturn.objects.filter(pk=ret.pk).update(
            voided_at=now, voided_by=owner, void_reason="x"
        )

    commit_fails(void_without_movement, "does not match its stock movements")
    commit_ok(lambda: void_both(owner, ret, header))


def test_a_live_return_with_a_return_void_movement_fails_at_commit(owner, supplier, lot):
    _ret, _h, line = full_return(owner, supplier, lot)
    commit_fails(
        lambda: _units(line, MovementKind.RETURN_VOID, 1), "does not match its stock movements"
    )


def test_the_service_path_passes_the_movement_check(owner, supplier, variant):
    from apps.stock.services.returns import void_return

    from .return_helpers import buy, item, make_return

    _purchase, lot = buy(owner, supplier, variant, qty=5)
    ret = make_return(owner, supplier, item(lot, 3))
    commit_ok(lambda: None)  # the pending checks of the receive pass
    void_return(ret.pk, actor=owner, reason="wrong goods")
    commit_ok(lambda: None)  # and those of the void
    assert checks.check_return_credit() == []


# ---- 9. deferred check of the supplier's credit ----------------------------------------------


def test_a_refund_within_the_credit_passes(owner, supplier, lot):
    full_return(owner, supplier, lot, total="10.00")
    commit_ok(lambda: new_refund(owner, supplier, "10.00"))


def test_a_refund_above_the_credit_fails_at_commit(owner, supplier, lot):
    full_return(owner, supplier, lot, total="10.00")
    commit_fails(lambda: new_refund(owner, supplier, "10.01"), "refunds")
    # two refunds that together exceed it
    new_refund(owner, supplier, "6.00")
    commit_fails(lambda: new_refund(owner, supplier, "4.01"), "refunds")


def test_a_refund_without_any_credit_fails_at_commit(owner, supplier):
    commit_fails(lambda: new_refund(owner, supplier, "1.00"), "refunds")


def test_a_refund_of_another_supplier_does_not_borrow_credit(owner, supplier, other_supplier, lot):
    full_return(owner, supplier, lot, total="10.00")
    commit_fails(lambda: new_refund(owner, other_supplier, "1.00"), "refunds")


def test_a_voided_refund_does_not_count(owner, supplier, lot):
    full_return(owner, supplier, lot, total="10.00")
    refund = new_refund(owner, supplier, "10.00")
    SupplierRefund.objects.filter(pk=refund.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="x"
    )
    commit_ok(lambda: new_refund(owner, supplier, "10.00"))


def test_placing_credit_below_the_refunds_fails_at_commit(owner, supplier, lot):
    purchase = lot.purchase_line.purchase
    _ret, header, _l = full_return(owner, supplier, lot, total="10.00")
    new_refund(owner, supplier, "7.00")
    commit_fails(lambda: allocate(owner, header, purchase, "3.01"), "refunds")
    commit_ok(lambda: allocate(owner, header, purchase, "3.00"))


def test_voiding_credit_below_the_refunds_fails_at_commit(owner, supplier, lot):
    ret, header, _l = full_return(owner, supplier, lot, total="10.00")
    refund = new_refund(owner, supplier, "4.00")
    commit_fails(lambda: void_both(owner, ret, header), "refunds")
    # void the refund first, then the credit
    SupplierRefund.objects.filter(pk=refund.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="x"
    )
    commit_ok(lambda: void_both(owner, ret, header))


def test_voiding_an_allocation_raises_credit_so_it_never_trips(owner, supplier, lot):
    purchase = lot.purchase_line.purchase
    _ret, header, _l = full_return(owner, supplier, lot, total="10.00")
    row = allocate(owner, header, purchase, "10.00")
    commit_ok(lambda: None)
    PurchasePayment.objects.filter(pk=row.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="x"
    )
    commit_ok(lambda: new_refund(owner, supplier, "10.00"))


def test_the_early_return_costs_nothing_without_refunds(owner, supplier, lot):
    full_return(owner, supplier, lot, total="10.00")
    with connection.cursor() as cur:
        cur.execute("SELECT stock_check_supplier_credit(%s)", [supplier.pk])


# ---- 10. 0009 replaced: a supplier change with a live return line -----------------------------


def test_db_refuses_a_supplier_change_while_a_live_return_line_exists(
    owner, supplier, other_supplier, lot
):
    purchase = lot.purchase_line.purchase
    full_return(owner, supplier, lot)
    refused(
        lambda: sql(
            "UPDATE stock_purchase SET supplier_id = %s WHERE id = %s",
            [other_supplier.pk, purchase.pk],
        ),
        "live purchase return",
    )
    assert Purchase.objects.get(pk=purchase.pk).supplier_id == supplier.pk
    # other updates are fine
    sql("UPDATE stock_purchase SET note = 'ok' WHERE id = %s", [purchase.pk])


def test_db_allows_the_change_once_the_return_is_voided(owner, supplier, other_supplier, lot):
    purchase = lot.purchase_line.purchase
    ret, header, _l = full_return(owner, supplier, lot)
    void_both(owner, ret, header)
    sql(
        "UPDATE stock_purchase SET supplier_id = %s WHERE id = %s",
        [other_supplier.pk, purchase.pk],
    )
    assert Purchase.objects.get(pk=purchase.pk).supplier_id == other_supplier.pk


def test_db_refuses_voiding_a_purchase_with_a_live_return_line(owner, supplier, lot):
    purchase = lot.purchase_line.purchase
    ret, header, _l = full_return(owner, supplier, lot)
    void_sql = (
        "UPDATE stock_purchase SET voided_at = now(), voided_by_id = %s, void_reason = 'x'"
        " WHERE id = %s"
    )
    refused(lambda: sql(void_sql, [owner.pk, purchase.pk]), "live purchase return cannot be voided")
    assert Purchase.objects.get(pk=purchase.pk).voided_at is None
    # once the return is voided the purchase can be voided
    void_both(owner, ret, header)
    sql(void_sql, [owner.pk, purchase.pk])
    assert Purchase.objects.get(pk=purchase.pk).voided_at is not None


def test_the_0009_allocation_guard_still_holds(owner, supplier, other_supplier, lot):
    purchase = lot.purchase_line.purchase
    _ret, header, _l = full_return(owner, supplier, lot, total="10.00")
    allocate(owner, header, purchase, "4.00")
    refused(
        lambda: sql(
            "UPDATE stock_purchase SET supplier_id = %s WHERE id = %s",
            [other_supplier.pk, purchase.pk],
        ),
        "live supplier payment allocation",
    )
    refused(
        lambda: sql(
            "UPDATE stock_purchase SET voided_at = now(), voided_by_id = %s,"
            " void_reason = 'x' WHERE id = %s",
            [owner.pk, purchase.pk],
        ),
        "live supplier payment allocation",
    )


def test_the_0010_guard_still_refuses_an_allocation_on_a_voided_purchase(
    owner, supplier, variant, make_lot
):
    dead = make_lot(variant, 1, supplier=supplier).purchase_line.purchase
    live_lot = make_lot(variant, 2, supplier=supplier)
    _ret, header, _l = full_return(owner, supplier, live_lot, total="10.00")
    Purchase.objects.filter(pk=dead.pk).update(
        voided_at=timezone.now(), voided_by=owner, void_reason="x"
    )
    refused(lambda: allocate(owner, header, dead, "1.00"), "voided purchase")


# ---- 11. check_return_credit --------------------------------------------------------------


def test_the_check_is_registered_and_one_statement(owner, supplier, lot, django_assert_num_queries):
    assert "check_return_credit" in {f.__name__ for f in checks.registered_checks()}
    full_return(owner, supplier, lot, total="10.00")
    new_refund(owner, supplier, "4.00")
    with django_assert_num_queries(1):
        assert checks.check_return_credit() == []
    assert checks.run_checks() == []


def test_the_check_reports_a_return_whose_header_drifted(owner, supplier, lot):
    ret, header, _l = full_return(owner, supplier, lot, total="10.00")
    found = corrupted(
        "UPDATE stock_supplierpayment SET reference = 'x' WHERE id = %s",
        checks.check_return_credit,
        [header.pk],
        table="stock_supplierpayment",
        trigger="stock_supplierpayment_void_only",
    )
    assert found == [f"Purchase return #{ret.pk}: its credit header or lines do not match"]
    found = corrupted(
        "UPDATE stock_purchasereturn SET voided_at = now(), voided_by_id = %s,"
        " void_reason = 'x' WHERE id = %s",
        checks.check_return_credit,
        [owner.pk, ret.pk],
    )
    assert len(found) == 1 and f"#{ret.pk}" in found[0]


def test_the_check_reports_a_line_whose_movements_do_not_match(owner, supplier, lot):
    ret, _h, line = full_return(owner, supplier, lot)
    expected = [f"Purchase return #{ret.pk}: its credit header or lines do not match"]
    # a movement is append-only: corrupt through a line of another quantity instead
    found = corrupted(
        "UPDATE stock_purchasereturnline SET qty = 2 WHERE id = %s",
        checks.check_return_credit,
        [line.pk],
        table="stock_purchasereturnline",
        trigger="stock_purchasereturnline_append_only",
    )
    assert found == expected
    # a voided return without its return_void movement
    found = corrupted(
        "UPDATE stock_purchasereturn SET voided_at = now(), voided_by_id = %s,"
        " void_reason = 'x' WHERE id = %s",
        checks.check_return_credit,
        [owner.pk, ret.pk],
    )
    assert len(found) == 1


def test_the_check_is_clean_for_a_voided_return_with_its_movements(owner, supplier, lot):
    ret, header, _l = full_return(owner, supplier, lot)
    void_both(owner, ret, header)
    assert checks.check_return_credit() == []


def test_the_check_reports_refunds_above_the_credit_without_amounts(owner, supplier, lot):
    full_return(owner, supplier, lot, total="10.00")
    refund = new_refund(owner, supplier, "4.00")
    found = corrupted(
        "UPDATE stock_supplierrefund SET amount = 99.99 WHERE id = %s",
        checks.check_return_credit,
        [refund.pk],
        table="stock_supplierrefund",
        trigger="stock_supplierrefund_void_only",
    )
    assert found == [f"Supplier #{supplier.pk}: refunds are more than its credit"]
    assert "99" not in found[0]


# ---- 12. migration 0011 reverse ------------------------------------------------------------


def _executor() -> MigrationExecutor:
    return MigrationExecutor(connection)


def _scalar(statement: str, params: list | None = None):
    with connection.cursor() as cur:
        cur.execute(statement, params or [])
        return cur.fetchone()[0]


def _prosrc(name: str) -> str:
    return _scalar("SELECT prosrc FROM pg_proc WHERE proname = %s", [name]) or ""


def _older_guards_in_place() -> bool:
    return _scalar(
        "SELECT count(*) FROM pg_trigger WHERE tgname = 'stock_purchase_alloc_guard'"
    ) == 1 and "voided purchase" in _prosrc("stock_purchasepayment_allocation_guard")


def _0011_guards_in_place() -> bool:
    return (
        _scalar("SELECT count(*) FROM pg_trigger WHERE tgname = 'stock_purchasereturn_invariant'")
        == 1
        and _scalar("SELECT count(*) FROM pg_proc WHERE proname = 'stock_check_supplier_credit'")
        == 1
        and "stock_check_supplier_credit" in _prosrc("stock_check_supplier_payment")
        and "purchase return" in _prosrc("stock_purchase_alloc_guard")
    )


@pytest.mark.django_db(transaction=True)
def test_reversing_0011_refuses_while_a_return_exists(owner, supplier, lot):
    with transaction.atomic():
        full_return(owner, supplier, lot)
    try:
        with pytest.raises(RuntimeError, match="purchase returns or supplier refunds"):
            _executor().migrate([("stock", "0010_allocation_not_on_voided")])
        assert PurchaseReturn.objects.count() == 1
        # refused before anything changed: the 0011 guards and the older guards are all there
        assert _0011_guards_in_place() and _older_guards_in_place()
    finally:
        call_command("migrate", verbosity=0)
    assert PurchaseReturn.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_reversing_0011_refuses_while_a_refund_exists(owner, supplier, lot):
    with transaction.atomic():
        full_return(owner, supplier, lot, total="10.00")
        new_refund(owner, supplier, "2.00")
    try:
        with pytest.raises(RuntimeError, match="purchase returns or supplier refunds"):
            _executor().migrate([("stock", "0010_allocation_not_on_voided")])
        assert SupplierRefund.objects.count() == 1
        assert _0011_guards_in_place() and _older_guards_in_place()
    finally:
        call_command("migrate", verbosity=0)


@pytest.mark.django_db(transaction=True)
def test_reversing_0011_works_without_returns_and_restores_the_older_guards(owner, supplier):
    try:
        _executor().migrate([("stock", "0010_allocation_not_on_voided")])
        assert _older_guards_in_place()
        assert not _0011_guards_in_place()
        # the 0008 / 0009 bodies are back
        assert "stock_check_supplier_credit" not in _prosrc("stock_check_supplier_payment")
        assert "purchase return" not in _prosrc("stock_purchase_alloc_guard")
        assert "purchase_return_id" not in _prosrc("stock_supplierpayment_invariant")
        assert _scalar("SELECT to_regclass('stock_purchasereturn')") is None
        assert _scalar("SELECT to_regclass('stock_purchasereturn_number_seq')") is None
        assert (
            _scalar("SELECT count(*) FROM pg_proc WHERE proname LIKE 'stock_purchasereturn%%'") == 0
        )
    finally:
        call_command("migrate", verbosity=0)
    assert _0011_guards_in_place() and _older_guards_in_place()
    assert _scalar("SELECT to_regclass('stock_purchasereturn_number_seq')") is not None


@pytest.mark.django_db(transaction=True)
def test_reversing_0012_restores_the_0011_bodies_and_shape(owner, supplier):
    try:
        _executor().migrate([("stock", "0011_purchase_return")])
        assert "stock_stockmovement_return_invariant" not in {
            r for (r,) in _rows("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")
        }
        assert "stock_stockmovement" not in _prosrc("stock_check_purchase_return")
        assert "cannot be voided" not in _prosrc("stock_purchase_alloc_guard")
        assert _0011_guards_in_place()
    finally:
        call_command("migrate", verbosity=0)
    assert "stock_stockmovement" in _prosrc("stock_check_purchase_return")
    assert "live purchase return cannot be voided" in _prosrc("stock_purchase_alloc_guard")
    assert (
        _scalar(
            "SELECT count(*) FROM pg_trigger WHERE tgname = 'stock_stockmovement_return_invariant'"
        )
        == 1
    )


def _rows(statement: str) -> list[tuple]:
    with connection.cursor() as cur:
        cur.execute(statement)
        return cur.fetchall()
