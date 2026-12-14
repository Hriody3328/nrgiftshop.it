from datetime import date
from decimal import Decimal

import pytest

from apps.audit.models import ActivityLog
from apps.stock.errors import (
    PermissionDeniedError,
    ShortStockError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import (
    DamagedLot,
    MovementKind,
    StockLot,
    StockMovement,
    SupplierCredit,
    VariantStock,
)
from apps.stock.services.damaged import (
    damaged_to_supplier,
    mark_damaged,
    repair,
    write_off,
)
from apps.stock.tests.reservation_helpers import hold_stock

from .test_services_adjustments import assert_consistent

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

NOTE = "broken in transit"


def _row(v) -> VariantStock:
    return VariantStock.objects.get(pk=v.pk)


def mark(owner, v, qty, **kw):
    kw.setdefault("note", NOTE)
    kw.setdefault("expected_on_hand", _row(v).on_hand)
    return mark_damaged(actor=owner, variant_id=v.pk, qty=qty, **kw)


@pytest.fixture
def damaged(owner, variant, make_lot):
    """5 units in one lot, 3 of them marked damaged: returns the DamagedLot."""
    make_lot(variant, 5, "10.00", date(2026, 1, 1))
    return mark(owner, variant, 3)[0]


def test_mark_takes_fifo_and_copies_the_origin_cost(owner, variant, make_lot):
    l1 = make_lot(variant, 3, "10.00", date(2026, 1, 1))
    l2 = make_lot(variant, 4, "12.00", date(2026, 2, 1), vat=False)
    lots = mark(owner, variant, 5)
    assert [(d.lot_id, d.qty_in, d.qty_left, d.unit_cost, d.cost_includes_vat) for d in lots] == [
        (l1.pk, 3, 3, Decimal("10.00"), True),
        (l2.pk, 2, 2, Decimal("12.00"), False),
    ]
    assert all(d.source == "stock" and d.created_by == owner and d.note == NOTE for d in lots)
    row = _row(variant)
    assert (row.on_hand, row.damaged) == (2, 5)
    moves = StockMovement.objects.filter(kind=MovementKind.DAMAGED_IN).order_by("id")
    assert [(m.on_hand_delta, m.damaged_delta, m.lot_id) for m in moves] == [
        (-3, 3, l1.pk),
        (-2, 2, l2.pk),
    ]
    assert len({m.batch for m in moves}) == 1
    assert_consistent(variant)


def test_mark_never_takes_reserved_and_is_all_or_nothing(owner, variant, make_lot):
    make_lot(variant, 5)
    hold_stock(variant, 4)
    with pytest.raises(ShortStockError):
        mark(owner, variant, 2)
    assert DamagedLot.objects.count() == 0 and _row(variant).damaged == 0
    mark(owner, variant, 1)
    assert_consistent(variant)


def test_mark_stale_bounds_and_note(owner, variant, make_lot):
    make_lot(variant, 5)
    with pytest.raises(StaleEditError):
        mark(owner, variant, 1, expected_on_hand=4)
    for qty in (0, -1, 100_000):
        with pytest.raises(ValidationFailed):
            mark(owner, variant, qty)
    for note in ("", "ab", "x" * 301):
        with pytest.raises(ValidationFailed):
            mark(owner, variant, 1, note=note)
    assert DamagedLot.objects.count() == 0


def test_write_off_lowers_damaged_only_and_logs_the_loss(owner, variant, damaged):
    batch = write_off(damaged.pk, actor=owner, qty=2, expected_qty_left=3, note="gone")
    damaged.refresh_from_db()
    row = _row(variant)
    assert (damaged.qty_left, row.damaged, row.on_hand) == (1, 1, 2)
    m = StockMovement.objects.get(kind=MovementKind.WRITE_OFF)
    assert (m.on_hand_delta, m.damaged_delta, m.batch, m.damaged_lot_id) == (
        0,
        -2,
        batch,
        damaged.pk,
    )
    log = ActivityLog.objects.get(action="stock.written_off")
    assert log.data["loss"] == "20.00" and log.data["qty"] == 2 and "gone" not in str(log.data)
    assert_consistent(variant)


def test_repair_puts_units_back_into_the_origin_lot(owner, variant, make_lot, damaged):
    newer = make_lot(variant, 2, "99.00", date(2026, 6, 1))
    lot = StockLot.objects.get(pk=damaged.lot_id)
    assert lot.qty_left == 2
    repair(damaged.pk, actor=owner, qty=2, expected_qty_left=3, note="fixed")
    lot.refresh_from_db()
    newer.refresh_from_db()
    damaged.refresh_from_db()
    assert (lot.qty_left, newer.qty_left, damaged.qty_left) == (4, 2, 1)
    assert lot.unit_cost == Decimal("10.00") and lot.received_on == date(2026, 1, 1)
    row = _row(variant)
    assert (row.on_hand, row.damaged) == (6, 1)
    m = StockMovement.objects.get(kind=MovementKind.REPAIR_IN)
    assert (m.on_hand_delta, m.damaged_delta, m.lot_id) == (2, -2, lot.pk)
    assert not StockLot.objects.filter(source="adjustment").exists()  # no new lot
    assert_consistent(variant)


def test_repair_everything_restores_the_lot_exactly(owner, variant, damaged):
    repair(damaged.pk, actor=owner, qty=3, expected_qty_left=3, note="all fixed")
    assert StockLot.objects.get(pk=damaged.lot_id).qty_left == 5
    assert (_row(variant).on_hand, _row(variant).damaged) == (5, 0)
    assert_consistent(variant)


def test_damaged_to_supplier_with_default_and_edited_credit(owner, variant, damaged, supplier):
    credit = damaged_to_supplier(
        damaged.pk,
        actor=owner,
        qty=1,
        expected_qty_left=3,
        supplier_id=supplier.pk,
        credit_amount=None,
        note="returned",
    )
    assert (credit.supplier, credit.amount, credit.created_by) == (
        supplier,
        Decimal("10.00"),
        owner,
    )
    credit2 = damaged_to_supplier(
        damaged.pk,
        actor=owner,
        qty=2,
        expected_qty_left=2,
        supplier_id=supplier.pk,
        credit_amount=Decimal("5.50"),
        note="returned",
    )
    assert credit2.amount == Decimal("5.50")
    damaged.refresh_from_db()
    assert damaged.qty_left == 0 and _row(variant).damaged == 0
    m = StockMovement.objects.filter(kind=MovementKind.SUPPLIER_RETURN).order_by("id").first()
    assert (m.supplier_credit, m.on_hand_delta, m.damaged_delta) == (credit, 0, -1)
    log = ActivityLog.objects.filter(action="stock.damaged_to_supplier").latest("id")
    assert log.data["credit_id"] == credit2.pk
    assert_consistent(variant)


def test_damaged_to_supplier_validation(owner, variant, damaged, supplier):
    base = {"actor": owner, "qty": 1, "expected_qty_left": 3, "note": NOTE}
    with pytest.raises(ValidationFailed) as exc:
        damaged_to_supplier(
            damaged.pk,
            supplier_id=None,
            credit_amount=None,
            **base,  # type: ignore[arg-type]
        )
    assert "supplier" in exc.value.errors
    for bad in (Decimal("-1"), Decimal(10**8), Decimal("1.234")):
        with pytest.raises(ValidationFailed):
            damaged_to_supplier(damaged.pk, supplier_id=supplier.pk, credit_amount=bad, **base)
    assert SupplierCredit.objects.count() == 0 and _row(variant).damaged == 3


@pytest.mark.parametrize("action", ["write_off", "repair", "supplier"])
def test_actions_are_idempotent_through_expected_qty_left(
    owner, variant, damaged, supplier, action
):
    def go(expected):
        kw = {"actor": owner, "qty": 1, "expected_qty_left": expected, "note": NOTE}
        if action == "write_off":
            return write_off(damaged.pk, **kw)
        if action == "repair":
            return repair(damaged.pk, **kw)
        return damaged_to_supplier(damaged.pk, supplier_id=supplier.pk, credit_amount=None, **kw)

    go(3)
    with pytest.raises(StaleEditError):
        go(3)  # the same POST again
    damaged.refresh_from_db()
    assert damaged.qty_left == 2
    assert StockMovement.objects.exclude(kind__in=["purchase_in", "damaged_in"]).count() == 1
    assert_consistent(variant)


@pytest.mark.parametrize("action", ["write_off", "repair", "supplier"])
def test_qty_bounds_never_go_negative(owner, damaged, supplier, action):
    def go(qty):
        kw = {"actor": owner, "qty": qty, "expected_qty_left": 3, "note": NOTE}
        if action == "write_off":
            return write_off(damaged.pk, **kw)
        if action == "repair":
            return repair(damaged.pk, **kw)
        return damaged_to_supplier(damaged.pk, supplier_id=supplier.pk, credit_amount=None, **kw)

    for qty in (0, -1, 4, 100_000):
        with pytest.raises(ValidationFailed):
            go(qty)
    damaged.refresh_from_db()
    assert damaged.qty_left == 3


def test_note_is_required_on_every_damaged_action(owner, damaged, supplier):
    for bad in ("", "ab"):
        with pytest.raises(ValidationFailed):
            write_off(damaged.pk, actor=owner, qty=1, expected_qty_left=3, note=bad)
        with pytest.raises(ValidationFailed):
            repair(damaged.pk, actor=owner, qty=1, expected_qty_left=3, note=bad)
        with pytest.raises(ValidationFailed):
            damaged_to_supplier(
                damaged.pk,
                actor=owner,
                qty=1,
                expected_qty_left=3,
                supplier_id=supplier.pk,
                credit_amount=None,
                note=bad,
            )


def test_unknown_damaged_lot_raises_does_not_exist(owner):
    with pytest.raises(DamagedLot.DoesNotExist):
        write_off(987654, actor=owner, qty=1, expected_qty_left=1, note=NOTE)


@pytest.mark.parametrize("who", ["staff", "customer", None])
def test_every_damaged_service_refuses_non_owners_directly(
    request, who, variant, damaged, supplier
):
    actor = request.getfixturevalue(who) if who else None
    with pytest.raises(PermissionDeniedError):
        mark_damaged(actor=actor, variant_id=variant.pk, qty=1, expected_on_hand=2, note=NOTE)
    with pytest.raises(PermissionDeniedError):
        write_off(damaged.pk, actor=actor, qty=1, expected_qty_left=3, note=NOTE)
    with pytest.raises(PermissionDeniedError):
        repair(damaged.pk, actor=actor, qty=1, expected_qty_left=3, note=NOTE)
    with pytest.raises(PermissionDeniedError):
        damaged_to_supplier(
            damaged.pk,
            actor=actor,
            qty=1,
            expected_qty_left=3,
            supplier_id=supplier.pk,
            credit_amount=None,
            note=NOTE,
        )
    damaged.refresh_from_db()
    assert damaged.qty_left == 3
    assert_consistent(variant)


def test_owner_demoted_after_the_call_started_is_refused(owner, damaged):
    from apps.accounts.models import User

    User.objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
    with pytest.raises(PermissionDeniedError):
        write_off(damaged.pk, actor=owner, qty=1, expected_qty_left=3, note=NOTE)


def test_one_log_row_per_write_and_no_note_text(owner, variant, make_lot):
    make_lot(variant, 4)
    mark(owner, variant, 2, note="private words here")
    rows = ActivityLog.objects.filter(action="stock.damaged_marked")
    assert rows.count() == 1
    d = rows.get().data
    assert d["qty"] == 2 and d["sku"] == variant.sku and len(d["damaged_lot_ids"]) == 1
    assert "private" not in str(d)


def test_repair_then_mark_again_keeps_invariants(owner, variant, make_lot):
    make_lot(variant, 4, "3.00")
    first = mark(owner, variant, 4)[0]
    repair(first.pk, actor=owner, qty=4, expected_qty_left=4, note="fixed all")
    second = mark(owner, variant, 4)[0]
    assert second.lot_id == first.lot_id
    write_off(second.pk, actor=owner, qty=4, expected_qty_left=4, note="lost it")
    assert (_row(variant).on_hand, _row(variant).damaged) == (0, 0)
    assert_consistent(variant)


def test_replayed_mark_damaged_batch_writes_nothing_even_when_on_hand_is_back(
    owner, variant, make_lot
):
    import uuid

    from apps.stock.errors import AlreadySavedError

    make_lot(variant, 5, "10.00", date(2026, 1, 1))
    batch = uuid.uuid4()
    mark(owner, variant, 2, batch=batch)
    # repair puts the units back: on_hand is 5 again, the same value the first form carried
    repair(
        DamagedLot.objects.get().pk,
        actor=owner,
        qty=2,
        expected_qty_left=2,
        note="repaired",
    )
    assert _row(variant).on_hand == 5
    moves = StockMovement.objects.count()
    with pytest.raises(AlreadySavedError):
        mark(owner, variant, 2, batch=batch, expected_on_hand=5)
    assert StockMovement.objects.count() == moves and _row(variant).damaged == 0
    assert_consistent(variant)
