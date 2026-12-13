from datetime import date
from decimal import Decimal

import pytest
from django.db.models import Sum

from apps.audit.models import ActivityLog
from apps.stock.errors import (
    PermissionDeniedError,
    ShortStockError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import (
    MovementKind,
    StockLot,
    StockMovement,
    SupplierCredit,
    VariantStock,
)
from apps.stock.services.adjustments import adjust_stock

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]

NOTE = "stock take"


def assert_consistent(*variants) -> None:
    """I1 / I7: counters = Σ lots = Σ movement deltas (both buckets); reserved <= on_hand."""
    from apps.stock.models import DamagedLot

    for v in variants:
        row = VariantStock.objects.get(pk=v.pk)
        lots = StockLot.objects.filter(variant=v).aggregate(s=Sum("qty_left"))["s"] or 0
        dmg = DamagedLot.objects.filter(variant=v).aggregate(s=Sum("qty_left"))["s"] or 0
        moves = StockMovement.objects.filter(variant=v).aggregate(
            oh=Sum("on_hand_delta"), dm=Sum("damaged_delta")
        )
        assert row.on_hand == lots == (moves["oh"] or 0), (row.on_hand, lots, moves)
        assert row.damaged == dmg == (moves["dm"] or 0), (row.damaged, dmg, moves)
        assert row.reserved <= row.on_hand


def _on_hand(v) -> int:
    return VariantStock.objects.get(pk=v.pk).on_hand


def adj(owner, v, mode, **kw):
    kw.setdefault("note", NOTE)
    kw.setdefault("expected_on_hand", _on_hand(v))
    return adjust_stock(actor=owner, variant_id=v.pk, mode=mode, **kw)


def test_add_creates_adjustment_lot_with_cost_and_today(owner, variant, make_lot, shop_settings):
    make_lot(variant, 2, "5.00")
    batch = adj(owner, variant, "add", qty=3, unit_cost=Decimal("7.50"))
    lot = StockLot.objects.get(variant=variant, source="adjustment")
    assert (lot.qty_in, lot.qty_left, lot.unit_cost) == (3, 3, Decimal("7.50"))
    assert (
        lot.purchase_line_id is None
        and lot.cost_includes_vat is shop_settings.purchase_rates_include_vat
    )
    from django.utils import timezone

    assert lot.received_on == timezone.localdate()
    assert _on_hand(variant) == 5
    m = StockMovement.objects.get(lot=lot)
    assert (m.kind, m.on_hand_delta, m.batch, m.user, m.note) == (
        MovementKind.ADJUST_IN,
        3,
        batch,
        owner,
        NOTE,
    )
    assert_consistent(variant)


def test_add_follows_current_iva_setting(owner, variant, shop_settings):
    shop_settings.purchase_rates_include_vat = not shop_settings.purchase_rates_include_vat
    shop_settings.save()
    adj(owner, variant, "add", qty=1, unit_cost=Decimal("1.00"), expected_on_hand=0)
    lot = StockLot.objects.get(variant=variant)
    assert lot.cost_includes_vat is shop_settings.purchase_rates_include_vat


def test_remove_spans_lots_fifo_and_books_one_movement_per_lot(owner, variant, make_lot):
    make_lot(variant, 3, "10.00", date(2026, 1, 1))
    make_lot(variant, 4, "12.00", date(2026, 2, 1))
    batch = adj(owner, variant, "remove", qty=5, reason="gift")
    lots = list(StockLot.objects.filter(variant=variant).order_by("received_on"))
    assert [lot.qty_left for lot in lots] == [0, 2]
    moves = StockMovement.objects.filter(batch=batch).order_by("id")
    assert [(m.kind, m.on_hand_delta, m.reason) for m in moves] == [
        (MovementKind.ADJUST_OUT, -3, "gift"),
        (MovementKind.ADJUST_OUT, -2, "gift"),
    ]
    assert _on_hand(variant) == 2
    assert_consistent(variant)


@pytest.mark.parametrize("reason", ["", "theft", "count"])
def test_remove_needs_a_valid_reason(owner, variant, make_lot, reason):
    make_lot(variant, 3)
    with pytest.raises(ValidationFailed) as exc:
        adj(owner, variant, "remove", qty=1, reason=reason)
    assert "reason" in exc.value.errors
    assert _on_hand(variant) == 3


@pytest.mark.parametrize("reason", ["gift", "sample", "lost", "other"])
def test_remove_accepts_every_reason(owner, variant, make_lot, reason):
    make_lot(variant, 3)
    adj(owner, variant, "remove", qty=1, reason=reason)
    assert StockMovement.objects.filter(kind="adjust_out").get().reason == reason


def test_remove_never_takes_reserved_units(owner, variant, make_lot):
    make_lot(variant, 5)
    VariantStock.objects.filter(pk=variant.pk).update(reserved=3)
    with pytest.raises(ShortStockError) as exc:
        adj(owner, variant, "remove", qty=3, reason="lost")
    assert exc.value.available == 2
    assert _on_hand(variant) == 5
    adj(owner, variant, "remove", qty=2, reason="lost")
    row = VariantStock.objects.get(pk=variant.pk)
    assert (row.on_hand, row.reserved) == (3, 3)
    assert_consistent(variant)


def test_remove_more_than_on_hand_is_short_and_writes_nothing(owner, variant, make_lot):
    make_lot(variant, 2)
    with pytest.raises(ShortStockError):
        adj(owner, variant, "remove", qty=3, reason="lost")
    assert StockMovement.objects.filter(kind="adjust_out").count() == 0
    assert_consistent(variant)


def test_count_down_removes_the_difference(owner, variant, make_lot):
    make_lot(variant, 6, "2.00")
    adj(owner, variant, "count", counted=4)
    assert _on_hand(variant) == 4
    m = StockMovement.objects.get(kind="adjust_out")
    assert (m.on_hand_delta, m.reason) == (-2, "count")
    assert_consistent(variant)


def test_count_up_adds_a_lot_at_the_latest_cost(owner, variant, make_lot):
    make_lot(variant, 2, "4.00", date(2026, 1, 1))
    make_lot(variant, 2, "9.00", date(2026, 3, 1))
    adj(owner, variant, "count", counted=7)
    lot = StockLot.objects.get(variant=variant, source="adjustment")
    assert (lot.qty_in, lot.unit_cost) == (3, Decimal("9.00"))
    assert _on_hand(variant) == 7
    assert_consistent(variant)


def test_count_up_with_an_explicit_cost(owner, variant, make_lot):
    make_lot(variant, 1, "4.00")
    adj(owner, variant, "count", counted=2, unit_cost=Decimal("1.25"))
    assert StockLot.objects.get(source="adjustment").unit_cost == Decimal("1.25")


def test_count_up_without_any_cost_is_422(owner, variant):
    with pytest.raises(ValidationFailed) as exc:
        adj(owner, variant, "count", counted=2)
    assert "unit_cost" in exc.value.errors


def test_count_never_touches_reserved(owner, variant, make_lot):
    make_lot(variant, 10)
    VariantStock.objects.filter(pk=variant.pk).update(reserved=4)
    with pytest.raises(ShortStockError):
        adj(owner, variant, "count", counted=3)  # would need 7 > 6 free
    adj(owner, variant, "count", counted=5)
    row = VariantStock.objects.get(pk=variant.pk)
    assert (row.on_hand, row.reserved) == (5, 4)


def test_count_equal_to_stock_and_out_of_range(owner, variant, make_lot):
    make_lot(variant, 3)
    for bad in (3, -1, 100_000):
        with pytest.raises(ValidationFailed) as exc:
            adj(owner, variant, "count", counted=bad)
        assert "counted" in exc.value.errors
    adj(owner, variant, "count", counted=0)
    assert _on_hand(variant) == 0


def test_supplier_return_takes_only_that_suppliers_lots_with_a_credit(
    owner, variant, make_lot, supplier
):
    from apps.stock.models import Supplier

    other = Supplier.objects.create(name="Altro")
    make_lot(variant, 3, "10.00", date(2026, 1, 1), supplier=other)
    mine = make_lot(variant, 4, "12.00", date(2026, 2, 1), supplier=supplier)
    batch = adj(owner, variant, "supplier", qty=2, supplier_id=supplier.pk)
    mine.refresh_from_db()
    assert mine.qty_left == 2
    assert StockLot.objects.get(variant=variant, qty_in=3).qty_left == 3
    credit = SupplierCredit.objects.get()
    assert (credit.supplier, credit.amount, credit.created_by) == (
        supplier,
        Decimal("24.00"),
        owner,
    )
    m = StockMovement.objects.get(batch=batch)
    assert (m.kind, m.supplier_credit, m.on_hand_delta, m.reason) == (
        MovementKind.SUPPLIER_RETURN,
        credit,
        -2,
        "supplier",
    )
    assert_consistent(variant)


def test_supplier_return_credit_is_editable(owner, variant, make_lot, supplier):
    make_lot(variant, 4, "12.00", supplier=supplier)
    adj(owner, variant, "supplier", qty=2, supplier_id=supplier.pk, credit_amount=Decimal("20.00"))
    assert SupplierCredit.objects.get().amount == Decimal("20.00")


def test_supplier_return_spans_that_suppliers_lots(owner, variant, make_lot, supplier):
    make_lot(variant, 3, "10.00", date(2026, 1, 1), supplier=supplier)
    make_lot(variant, 2, "12.00", date(2026, 2, 1), supplier=supplier)
    adj(owner, variant, "supplier", qty=5, supplier_id=supplier.pk)
    assert SupplierCredit.objects.get().amount == Decimal("54.00")
    assert StockMovement.objects.filter(kind="supplier_return").count() == 2
    assert_consistent(variant)


def test_supplier_return_more_than_the_suppliers_lots_is_short(owner, variant, make_lot, supplier):
    from apps.stock.models import Supplier

    make_lot(variant, 2, "10.00", supplier=supplier)
    make_lot(variant, 9, "10.00", supplier=Supplier.objects.create(name="Altro"))
    with pytest.raises(ShortStockError) as exc:
        adj(owner, variant, "supplier", qty=3, supplier_id=supplier.pk)
    assert exc.value.available == 2
    assert SupplierCredit.objects.count() == 0
    assert_consistent(variant)


def test_supplier_return_needs_a_known_supplier_and_bounded_credit(
    owner, variant, make_lot, supplier
):
    make_lot(variant, 3, supplier=supplier)
    for kw in ({}, {"supplier_id": 99999}):
        with pytest.raises(ValidationFailed) as exc:
            adj(owner, variant, "supplier", qty=1, **kw)
        assert "supplier" in exc.value.errors
    for bad in (Decimal("-1"), Decimal(10**8), Decimal("1.234")):
        with pytest.raises(ValidationFailed):
            adj(owner, variant, "supplier", qty=1, supplier_id=supplier.pk, credit_amount=bad)
    assert SupplierCredit.objects.count() == 0 and _on_hand(variant) == 3


def test_huge_default_credit_is_422_not_a_db_error(owner, variant, make_lot, supplier):
    make_lot(variant, 99_999, "99999.99", supplier=supplier)
    with pytest.raises(ValidationFailed):
        adj(owner, variant, "supplier", qty=99_999, supplier_id=supplier.pk)
    assert _on_hand(variant) == 99_999


@pytest.mark.parametrize("note", ["", "  ", "ab", "x" * 301])
def test_note_is_always_required(owner, variant, make_lot, note):
    make_lot(variant, 3)
    with pytest.raises(ValidationFailed) as exc:
        adj(owner, variant, "remove", qty=1, reason="lost", note=note)
    assert "note" in exc.value.errors


def test_stale_expected_on_hand_is_409_and_a_repeat_writes_once(owner, variant, make_lot):
    make_lot(variant, 5)
    adj(owner, variant, "remove", qty=1, reason="lost", expected_on_hand=5)
    with pytest.raises(StaleEditError):
        adj(owner, variant, "remove", qty=1, reason="lost", expected_on_hand=5)
    assert _on_hand(variant) == 4
    assert StockMovement.objects.filter(kind="adjust_out").count() == 1


def test_unknown_mode_and_bounds(owner, variant, make_lot):
    make_lot(variant, 3)
    with pytest.raises(ValidationFailed):
        adj(owner, variant, "explode", qty=1)
    for qty in (0, -1, 100_000, None):
        with pytest.raises((ValidationFailed, TypeError)):
            adj(owner, variant, "remove", qty=qty, reason="lost")
    with pytest.raises(ValidationFailed):
        adj(owner, variant, "add", qty=1)  # no unit cost
    for cost in (Decimal(100_000), Decimal("-1"), Decimal("1.234")):
        with pytest.raises(ValidationFailed):
            adj(owner, variant, "add", qty=1, unit_cost=cost)
    with pytest.raises(TypeError):
        adj(owner, variant, "add", qty=1, unit_cost=1.5)
    assert _on_hand(variant) == 3


def test_unknown_variant_is_422(owner):
    with pytest.raises(ValidationFailed):
        adjust_stock(
            actor=owner,
            variant_id=987654,
            mode="add",
            expected_on_hand=0,
            note=NOTE,
            qty=1,
            unit_cost=Decimal("1.00"),
        )


@pytest.mark.parametrize("who", ["staff", "customer", None])
def test_every_mode_refuses_non_owners_even_called_directly(
    request, who, variant, make_lot, supplier
):
    make_lot(variant, 5, supplier=supplier)
    actor = request.getfixturevalue(who) if who else None
    base = {"actor": actor, "variant_id": variant.pk, "expected_on_hand": 5, "note": NOTE}
    calls = [
        {"mode": "count", "counted": 1},
        {"mode": "add", "qty": 1, "unit_cost": Decimal("1.00")},
        {"mode": "remove", "qty": 1, "reason": "lost"},
        {"mode": "supplier", "qty": 1, "supplier_id": supplier.pk},
    ]
    for kw in calls:
        with pytest.raises(PermissionDeniedError):
            adjust_stock(**base, **kw)
    assert (
        _on_hand(variant) == 5
        and StockMovement.objects.filter(kind__startswith="adjust").count() == 0
    )


def test_owner_deactivated_after_the_call_started_is_refused(owner, variant, make_lot, make_user):
    make_lot(variant, 3)
    from apps.accounts.models import User

    User.objects.filter(pk=owner.pk).update(is_active=False)  # `owner` object still says active
    with pytest.raises(PermissionDeniedError):
        adj(owner, variant, "remove", qty=1, reason="lost")
    assert _on_hand(variant) == 3


def test_owner_demoted_after_the_call_started_is_refused(owner, variant, make_lot):
    make_lot(variant, 3)
    from apps.accounts.models import User

    User.objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
    with pytest.raises(PermissionDeniedError):
        adj(owner, variant, "remove", qty=1, reason="lost")


def test_one_activity_row_per_write_without_note_text(owner, variant, make_lot, supplier):
    make_lot(variant, 6, "3.00", supplier=supplier)
    batch = adj(owner, variant, "remove", qty=2, reason="sample", note="secret customer name")
    rows = ActivityLog.objects.filter(action="stock.adjusted")
    assert rows.count() == 1
    row = rows.get()
    assert (row.object_type, row.object_id, row.actor) == ("stock.variant", str(variant.pk), owner)
    d = row.data
    assert d["sku"] == variant.sku and d["mode"] == "remove" and d["reason"] == "sample"
    assert d["delta"] == -2 and d["on_hand"] == [6, 4] and d["batch"] == str(batch)
    assert d["lots"] == [{"lot_id": StockLot.objects.get(variant=variant).pk, "qty": 2}]
    assert d["credit_id"] is None
    assert "secret" not in str(row.data)
    adj(owner, variant, "supplier", qty=1, supplier_id=supplier.pk)
    last = ActivityLog.objects.filter(action="stock.adjusted").latest("id")
    assert last.data["credit_id"] == SupplierCredit.objects.get().pk
    assert ActivityLog.objects.filter(action="stock.adjusted").count() == 2


def test_failed_adjustment_writes_no_log_and_no_movement(owner, variant, make_lot):
    make_lot(variant, 1)
    before = ActivityLog.objects.count()
    with pytest.raises(ShortStockError):
        adj(owner, variant, "remove", qty=2, reason="lost")
    assert ActivityLog.objects.count() == before


# ---- fix round 1: IVA modes never mix, one-time batch -------------------------------------------


def test_count_up_ignores_lots_in_the_other_iva_mode(owner, variant, make_lot, shop_settings):
    current = shop_settings.purchase_rates_include_vat
    make_lot(variant, 2, "4.00", date(2026, 1, 1), vat=current)
    make_lot(variant, 2, "9.00", date(2026, 3, 1), vat=not current)  # newer, other mode
    adj(owner, variant, "count", counted=5)
    assert StockLot.objects.get(variant=variant, source="adjustment").unit_cost == Decimal("4.00")


def test_count_up_with_only_other_mode_lots_asks_for_the_cost(
    owner, variant, make_lot, shop_settings
):
    make_lot(variant, 2, "9.00", date(2026, 3, 1), vat=not shop_settings.purchase_rates_include_vat)
    with pytest.raises(ValidationFailed) as exc:
        adj(owner, variant, "count", counted=5)
    assert "unit_cost" in exc.value.errors
    assert not StockLot.objects.filter(variant=variant, source="adjustment").exists()


def test_count_up_never_uses_an_adjustment_lot_cost(owner, variant, shop_settings):
    adj(owner, variant, "add", qty=1, unit_cost=Decimal("3.00"), expected_on_hand=0)
    with pytest.raises(ValidationFailed) as exc:
        adj(owner, variant, "count", counted=4)
    assert "unit_cost" in exc.value.errors


def test_replayed_batch_writes_nothing_even_when_on_hand_is_back(owner, variant, make_lot):
    import uuid

    from apps.stock.errors import AlreadySavedError

    make_lot(variant, 5, "4.00")
    batch = uuid.uuid4()
    adj(owner, variant, "remove", qty=2, reason="lost", batch=batch)
    adj(owner, variant, "add", qty=2, unit_cost=Decimal("4.00"))  # on_hand is 5 again (ABA)
    moves = StockMovement.objects.count()
    with pytest.raises(AlreadySavedError):
        adj(owner, variant, "remove", qty=2, reason="lost", batch=batch, expected_on_hand=5)
    assert _on_hand(variant) == 5 and StockMovement.objects.count() == moves
    assert StockMovement.objects.filter(batch=batch).count() == 1
    assert_consistent(variant)


def test_the_given_batch_is_the_one_returned_and_stored(owner, variant, make_lot):
    import uuid

    make_lot(variant, 5)
    batch = uuid.uuid4()
    assert adj(owner, variant, "remove", qty=1, reason="gift", batch=batch) == batch
    assert StockMovement.objects.filter(batch=batch).exists()
