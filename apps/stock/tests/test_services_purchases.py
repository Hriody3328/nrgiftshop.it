import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.stock.errors import (
    DuplicateEntryError,
    LockedError,
    PermissionDeniedError,
    ShortStockError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import MovementKind, Purchase, PurchaseLine, StockLot, StockMovement
from apps.stock.models import VariantStock as Counter
from apps.stock.services.fifo import take_fifo
from apps.stock.services.locks import lock_stock
from apps.stock.services.purchases import LineInput, receive_purchase, void_purchase
from apps.stock.tests.reservation_helpers import hold_stock

from .purchase_helpers import lot_of, receive, set_created_at, today

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]


@pytest.fixture
def clock(monkeypatch):
    """Freeze `timezone.now` (and so localdate / auto_now) at a chosen instant."""

    def _set(value: datetime) -> None:
        monkeypatch.setattr(timezone, "now", lambda: value)

    return _set


def _counter(variant) -> Counter:
    return Counter.objects.get(pk=variant.pk)


def test_receive_books_lot_counter_and_movement(staff, variant, variant2, supplier):
    p = receive(staff, (variant, 3, "10.00"), (variant2, 2, "12.50"), supplier_id=supplier.pk)
    assert p.created_by == staff and p.supplier == supplier and p.rates_include_vat is True
    assert _counter(variant).on_hand == 3 and _counter(variant2).on_hand == 2
    lot = lot_of(p, variant)
    assert (lot.qty_in, lot.qty_left, lot.unit_cost, lot.received_on) == (
        3,
        3,
        Decimal("10.00"),
        p.date,
    )
    assert lot.cost_includes_vat is True and lot.source == "purchase"
    moves = list(StockMovement.objects.filter(purchase_line__purchase=p).order_by("id"))
    assert [m.kind for m in moves] == [MovementKind.PURCHASE_IN] * 2
    assert len({m.batch for m in moves}) == 1  # one batch for the whole purchase
    assert {m.on_hand_delta for m in moves} == {3, 2} and moves[0].user == staff
    assert [ln.position for ln in p.lines.order_by("position")] == [0, 1]


@pytest.mark.parametrize("include", [True, False])
def test_iva_mode_is_copied_from_settings(owner, variant, shop_settings, include):
    shop_settings.purchase_rates_include_vat = include
    shop_settings.save()
    bill = None if include else Decimal("6.10")  # plan-018: rates without IVA need the bill
    p = receive(owner, (variant, 1, "5.00"), expected_rates_include_vat=include, bill_total=bill)
    assert p.rates_include_vat is include
    assert lot_of(p, variant).cost_includes_vat is include


def test_iva_mode_mismatch_is_409_and_writes_nothing(owner, variant, shop_settings):
    shop_settings.purchase_rates_include_vat = False
    shop_settings.save()
    with pytest.raises(StaleEditError):
        receive(owner, (variant, 1, "5.00"), expected_rates_include_vat=True)
    assert not Purchase.objects.exists() and _counter(variant).on_hand == 0


def test_fifo_value_across_two_purchases(owner, variant):
    receive(owner, (variant, 3, "10.00"), date=today() - timedelta(days=2))
    receive(owner, (variant, 2, "12.00"), date=today() - timedelta(days=1))
    with transaction.atomic():
        stock = lock_stock([variant.pk])[variant.pk]
        taken = take_fifo(stock, 5)
    assert [(t.qty, t.unit_cost) for t in taken] == [(3, Decimal("10.00")), (2, Decimal("12.00"))]
    assert sum(t.qty * t.unit_cost for t in taken) == Decimal("54.00")


def test_backdated_purchase_is_older_stock(owner, variant):
    receive(owner, (variant, 1, "20.00"))
    receive(owner, (variant, 1, "10.00"), date=today() - timedelta(days=30))
    with transaction.atomic():
        stock = lock_stock([variant.pk])[variant.pk]
        (first,) = take_fifo(stock, 1)
    assert first.unit_cost == Decimal("10.00")


def test_audit_row_content_has_no_note_or_pii(staff, variant, supplier):
    p = receive(
        staff,
        (variant, 2, "4.50"),
        supplier_id=supplier.pk,
        note="private words",
        invoice_ref="F-1",
    )
    (row,) = ActivityLog.objects.filter(action="stock.purchase_created")
    assert row.object_type == "stock.purchase" and row.object_id == str(p.pk)
    assert row.actor == staff
    assert row.data == {
        "supplier_id": supplier.pk,
        "date": p.date.isoformat(),
        "rates_include_vat": True,
        "bill_total": None,
        "credit": "0.00",
        "lines": [{"variant_id": variant.pk, "sku": variant.sku, "qty": 2, "unit_cost": "4.50"}],
    }
    assert "private" not in str(row.data)


@pytest.mark.parametrize("who", ["none", "customer"])
def test_actors_refused(who, customer, variant):
    with pytest.raises(PermissionDeniedError):
        receive(None if who == "none" else customer, (variant, 1, "1.00"))


def test_inactive_and_just_deactivated_actor_refused(staff, variant):
    type(staff).objects.filter(pk=staff.pk).update(is_active=False)
    with pytest.raises(PermissionDeniedError):
        receive(staff, (variant, 1, "1.00"))  # `staff` object still says active
    assert not Purchase.objects.exists()


@pytest.mark.parametrize(
    ("lines", "key"),
    [
        ([], "lines"),
        ([(0, "1.00")], "lines.0.qty"),
        ([(100000, "1.00")], "lines.0.qty"),
        ([(1, "100000.00")], "lines.0.unit_cost"),
        ([(1, "-0.01")], "lines.0.unit_cost"),
        ([(1, "1.005")], "lines.0.unit_cost"),
        ([(1, "NaN")], "lines.0.unit_cost"),
    ],
)
def test_line_bounds(owner, variant, lines, key):
    items = [LineInput(variant.pk, q, Decimal(c)) for q, c in lines]
    with pytest.raises(ValidationFailed) as exc:
        receive_purchase(
            actor=owner,
            entry_key=uuid.uuid4(),
            supplier_id=None,
            date=today(),
            lines=items,
        )
    assert key in exc.value.errors
    assert not Purchase.objects.exists()


def test_zero_cost_is_allowed_and_float_is_a_type_error(owner, variant):
    receive(owner, (variant, 1, "0.00"))
    with pytest.raises(TypeError):
        receive_purchase(
            actor=owner,
            entry_key=uuid.uuid4(),
            supplier_id=None,
            date=today(),
            lines=[LineInput(variant.pk, 1, 1.5)],  # type: ignore[arg-type]
        )


def test_too_many_lines_and_duplicate_variant(owner, variant, settings):
    settings.STOCK_PURCHASE_MAX_LINES = 1
    with pytest.raises(ValidationFailed):
        receive(owner, (variant, 1, "1.00"), (variant, 1, "1.00"))
    settings.STOCK_PURCHASE_MAX_LINES = 100
    with pytest.raises(ValidationFailed) as exc:
        receive(owner, (variant, 1, "1.00"), (variant, 2, "1.00"))
    assert "lines.1.variant" in exc.value.errors


def test_missing_variant_is_422(owner, variant):
    with pytest.raises(ValidationFailed) as exc:
        receive_purchase(
            actor=owner,
            entry_key=uuid.uuid4(),
            supplier_id=None,
            date=today(),
            lines=[LineInput(variant.pk + 9999, 1, Decimal("1.00"))],
        )
    assert "variant" in exc.value.errors


def test_date_window(owner, variant, clock):
    clock(timezone.make_aware(datetime(2026, 12, 12, 0, 30)))  # Rome just after midnight
    receive(owner, (variant, 1, "1.00"), date=timezone.localdate())
    receive(owner, (variant, 1, "1.00"), date=timezone.localdate() - timedelta(days=365))
    for bad in (
        timezone.localdate() + timedelta(days=1),
        timezone.localdate() - timedelta(days=366),
    ):
        with pytest.raises(ValidationFailed) as exc:
            receive(owner, (variant, 1, "1.00"), date=bad)
        assert "date" in exc.value.errors


def test_inactive_or_missing_supplier_is_422(owner, variant, supplier):
    type(supplier).objects.filter(pk=supplier.pk).update(active=False)
    for sid in (supplier.pk, supplier.pk + 999):
        with pytest.raises(ValidationFailed) as exc:
            receive(owner, (variant, 1, "1.00"), supplier_id=sid)
        assert "supplier" in exc.value.errors


def test_text_bounds(owner, variant):
    for kw in ({"invoice_ref": "x" * 61}, {"invoice_ref": "a\nb"}, {"note": "n" * 501}):
        with pytest.raises(ValidationFailed):
            receive(owner, (variant, 1, "1.00"), **kw)


def test_idempotent_replay_by_same_user(staff, variant):
    key = uuid.uuid4()
    first = receive(staff, (variant, 2, "3.00"), entry_key=key)
    again, created = receive_purchase(
        actor=staff,
        entry_key=key,
        supplier_id=None,
        date=today(),
        lines=[LineInput(variant.pk, 2, Decimal("3.00"))],
    )
    assert created is False and again.pk == first.pk
    assert Purchase.objects.count() == 1 and _counter(variant).on_hand == 2
    assert ActivityLog.objects.filter(action="stock.purchase_created").count() == 1


def test_cross_user_entry_key_is_409_and_leaks_nothing(staff, owner, variant):
    key = uuid.uuid4()
    mine = receive(staff, (variant, 2, "7.77"), entry_key=key, note="mine")
    with pytest.raises(DuplicateEntryError) as exc:
        receive_purchase(
            actor=owner,
            entry_key=key,
            supplier_id=None,
            date=today(),
            lines=[LineInput(variant.pk, 1, Decimal("1.00"))],
        )
    text = f"{exc.value} {exc.value.reasons}"
    assert str(mine.pk) not in text and "7.77" not in text and "mine" not in text
    assert Purchase.objects.count() == 1 and _counter(variant).on_hand == 2


def test_entry_key_race_savepoint_returns_the_winner(staff, variant, monkeypatch):
    """The early look-ups miss (as when another request commits in between); the UNIQUE
    violation is caught in a savepoint and the winner is returned."""
    key = uuid.uuid4()
    first = receive(staff, (variant, 2, "3.00"), entry_key=key)
    import apps.stock.services.purchases as mod

    calls = {"n": 0}
    real = mod._replay

    def blind(entry_key, actor):
        calls["n"] += 1
        return None if calls["n"] <= 2 else real(entry_key, actor)

    monkeypatch.setattr(mod, "_replay", blind)
    again, created = receive_purchase(
        actor=staff,
        entry_key=key,
        supplier_id=None,
        date=today(),
        lines=[LineInput(variant.pk, 2, Decimal("3.00"))],
    )
    assert (again.pk, created) == (first.pk, False)
    assert Purchase.objects.count() == 1 and _counter(variant).on_hand == 2


def test_failure_rolls_everything_back(owner, variant, variant2):
    with pytest.raises(ValidationFailed):
        receive(owner, (variant, 1, "1.00"), (variant2, 1, "1.00"), supplier_id=99999)
    assert not StockLot.objects.exists() and _counter(variant).on_hand == 0


# ---- void --------------------------------------------------------------------------------------


def _void(purchase, actor, reason="wrong supplier", **kw):
    purchase.refresh_from_db()
    return void_purchase(
        purchase.pk, actor=actor, loaded_at=purchase.updated_at, reason=reason, **kw
    )


def test_void_unused_gives_the_stock_back(owner, variant, variant2):
    p = receive(owner, (variant, 3, "10.00"), (variant2, 2, "5.00"))
    out = _void(p, owner)
    assert (
        out.voided_at is not None and out.voided_by == owner and out.void_reason == "wrong supplier"
    )
    assert _counter(variant).on_hand == 0 and _counter(variant2).on_hand == 0
    lots = StockLot.objects.filter(purchase_line__purchase=p)
    assert all(lot.qty_left == 0 and lot.voided_at for lot in lots)
    assert not PurchaseLine.objects.filter(purchase=p, voided_at__isnull=True).exists()
    fixes = StockMovement.objects.filter(kind=MovementKind.PURCHASE_FIX)
    assert sorted(m.on_hand_delta for m in fixes) == [-3, -2]
    (row,) = ActivityLog.objects.filter(action="stock.purchase_voided")
    assert row.data == {
        "lines": 2,
        "qty": 5,
        "payments": 0,
        "paid": "0.00",
        "credit_returned": "0.00",
        "credit_made": "0.00",
    }
    assert "wrong" not in str(row.data)


def test_void_reason_is_required(owner, variant):
    p = receive(owner, (variant, 1, "1.00"))
    for bad in ("", "  ", "ab", "x" * 301):
        with pytest.raises(ValidationFailed) as exc:
            _void(p, owner, bad)
        assert "reason" in exc.value.errors
    assert _counter(variant).on_hand == 1


def test_void_used_purchase_is_409(owner, variant):
    p = receive(owner, (variant, 3, "10.00"))
    with transaction.atomic():
        take_fifo(lock_stock([variant.pk])[variant.pk], 1)
    with pytest.raises(LockedError):
        _void(p, owner)
    p.refresh_from_db()
    assert p.voided_at is None and _counter(variant).on_hand == 2


def test_void_with_reserved_units_is_409_and_changes_nothing(owner, variant):
    p = receive(owner, (variant, 3, "10.00"))
    hold_stock(variant, 3)  # plan-005 reserves; set directly
    with pytest.raises(ShortStockError) as exc:
        _void(p, owner)
    assert exc.value.variant_id == variant.pk and exc.value.available == 0
    p.refresh_from_db()
    assert p.voided_at is None and lot_of(p, variant).qty_left == 3
    assert not StockMovement.objects.filter(kind=MovementKind.PURCHASE_FIX).exists()


def test_void_twice_is_409(owner, variant):
    p = receive(owner, (variant, 1, "1.00"))
    _void(p, owner)
    with pytest.raises(LockedError):
        _void(p, owner)


def test_void_stale_form_is_409(owner, variant):
    p = receive(owner, (variant, 1, "1.00"))
    stale = p.updated_at
    p.refresh_from_db()
    Purchase.objects.get(pk=p.pk).save()  # bumps updated_at
    with pytest.raises(StaleEditError):
        void_purchase(p.pk, actor=owner, loaded_at=stale, reason="because")


def test_void_window_for_the_author_at_the_24h_boundary(staff, variant, clock):
    t0 = timezone.make_aware(datetime(2026, 12, 10, 12, 0))
    p = receive(staff, (variant, 1, "1.00"), date=t0.date())
    set_created_at(p, t0)
    clock(t0 + timedelta(hours=24) - timedelta(seconds=1))
    out = void_purchase(p.pk, actor=staff, loaded_at=p.updated_at, reason="typo in qty")
    assert out.voided_at is not None


def test_void_after_24h_author_locked_owner_allowed_other_staff_denied(
    staff, owner, make_user, variant, clock
):
    other = make_user("staff2@example.test", "staff")
    t0 = timezone.make_aware(datetime(2026, 12, 10, 12, 0))
    p = receive(staff, (variant, 1, "1.00"), date=t0.date())
    set_created_at(p, t0)
    clock(t0 + timedelta(hours=24))
    with pytest.raises(LockedError):
        _void(p, staff)
    with pytest.raises(PermissionDeniedError):
        _void(p, other)
    clock(t0 + timedelta(days=60))
    assert _void(p, owner).voided_at is not None


def test_void_refuses_customer_and_none(customer, owner, variant):
    p = receive(owner, (variant, 1, "1.00"))
    for actor in (None, customer):
        with pytest.raises(PermissionDeniedError):
            _void(p, actor)


def test_counters_equal_lots_after_receive_and_void(owner, variant):
    p = receive(owner, (variant, 4, "2.00"))
    receive(owner, (variant, 2, "3.00"))
    _void(p, owner)
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")  # the deferred invariant trigger agrees
    assert _counter(variant).on_hand == 2


@pytest.mark.parametrize("value", ["1E+30", "-1E+30", "NaN", "Infinity", "100000", "0.005"])
def test_money_bounds_never_crash(value):
    from decimal import Decimal

    from apps.stock.errors import ValidationFailed
    from apps.stock.services._common import check_unit_cost

    with pytest.raises(ValidationFailed):
        check_unit_cost(Decimal(value))
