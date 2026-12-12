from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.stock.errors import (
    LockedError,
    NothingChangedError,
    PermissionDeniedError,
    ShortStockError,
    StaleEditError,
    ValidationFailed,
)
from apps.stock.models import MovementKind, Purchase, PurchaseLine, StockLot, StockMovement
from apps.stock.models import VariantStock as Counter
from apps.stock.services.fifo import take_fifo
from apps.stock.services.locks import lock_stock
from apps.stock.services.purchase_edit import LineEdit, update_purchase

from .purchase_helpers import edit_kwargs, lot_of, post_lines, receive, set_created_at, today

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_settings")]


@pytest.fixture
def clock(monkeypatch):
    def _set(value: datetime) -> None:
        monkeypatch.setattr(timezone, "now", lambda: value)

    return _set


def _edit(purchase, actor, **over):
    return update_purchase(purchase.pk, actor=actor, **edit_kwargs(purchase, **over))


def _on_hand(variant) -> int:
    return Counter.objects.get(pk=variant.pk).on_hand


def _use(variant, qty):
    with transaction.atomic():
        take_fifo(lock_stock([variant.pk])[variant.pk], qty)


def _consistent():
    with connection.cursor() as cur:
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_header_edit_logs_old_new_but_not_the_note(staff, variant, supplier):
    p = receive(staff, (variant, 2, "5.00"), invoice_ref="A-1", note="old note")
    out = _edit(p, staff, supplier_id=supplier.pk, invoice_ref="A-2", note="secret new note")
    assert (
        out.supplier_id == supplier.pk
        and out.invoice_ref == "A-2"
        and out.note == "secret new note"
    )
    (row,) = ActivityLog.objects.filter(action="stock.purchase_updated")
    assert row.data["changes"] == {"supplier_id": [None, supplier.pk]}
    assert row.data["text_fields"] == ["invoice_ref", "note"]
    assert (
        "secret" not in str(row.data) and "A-1" not in str(row.data) and "A-2" not in str(row.data)
    )


def test_qty_up_and_down_write_purchase_fix(owner, variant):
    p = receive(owner, (variant, 5, "10.00"))
    ln = post_lines(p)[0]
    _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 8, ln.unit_cost)])
    assert _on_hand(variant) == 8 and lot_of(p, variant).qty_in == 8
    p.refresh_from_db()
    _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 6, ln.unit_cost)])
    lot = lot_of(p, variant)
    assert (_on_hand(variant), lot.qty_in, lot.qty_left) == (6, 6, 6)
    deltas = StockMovement.objects.filter(kind=MovementKind.PURCHASE_FIX).order_by("id")
    assert [m.on_hand_delta for m in deltas] == [3, -2]
    assert PurchaseLine.objects.get(pk=ln.line_id).qty == 6
    a, _ = ActivityLog.objects.filter(action="stock.purchase_updated").order_by("id")
    assert a.data["lines"]["changed"] == {str(ln.line_id): {"qty": [5, 8]}}
    _consistent()


def test_qty_below_used_is_422_and_at_used_is_ok(owner, variant):
    p = receive(owner, (variant, 5, "10.00"))
    _use(variant, 3)
    ln = post_lines(p)[0]
    with pytest.raises(ValidationFailed) as exc:
        _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 2, ln.unit_cost)])
    assert "lines.0.qty" in exc.value.errors
    _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 3, ln.unit_cost)])
    lot = lot_of(p, variant)
    assert (lot.qty_in, lot.qty_left, _on_hand(variant)) == (3, 0, 0)
    _consistent()


def test_qty_decrease_into_reserved_is_409(owner, variant):
    p = receive(owner, (variant, 5, "10.00"))
    Counter.objects.filter(pk=variant.pk).update(reserved=4)
    ln = post_lines(p)[0]
    with pytest.raises(ShortStockError):
        _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 3, ln.unit_cost)])
    assert lot_of(p, variant).qty_in == 5 and _on_hand(variant) == 5
    _edit(
        p, owner, lines=[LineEdit(ln.line_id, variant.pk, 4, ln.unit_cost)]
    )  # exactly the free unit
    assert _on_hand(variant) == 4


def test_cost_change_on_a_used_lot_is_logged_and_future_only(owner, variant):
    p = receive(owner, (variant, 5, "10.00"))
    _use(variant, 2)
    ln = post_lines(p)[0]
    _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 5, Decimal("11.50"))])
    assert lot_of(p, variant).unit_cost == Decimal("11.50")
    assert PurchaseLine.objects.get(pk=ln.line_id).unit_cost == Decimal("11.50")
    row = ActivityLog.objects.get(action="stock.purchase_updated")
    assert row.data["lines"]["changed"] == {str(ln.line_id): {"unit_cost": ["10.00", "11.50"]}}
    assert not StockMovement.objects.filter(kind=MovementKind.PURCHASE_FIX).exists()


def test_add_a_line(owner, variant, variant2):
    p = receive(owner, (variant, 1, "1.00"))
    _edit(p, owner, lines=[*post_lines(p), LineEdit(None, variant2.pk, 4, Decimal("2.00"))])
    lot = lot_of(p, variant2)
    assert (lot.qty_in, lot.unit_cost, lot.received_on) == (4, Decimal("2.00"), p.date)
    assert _on_hand(variant2) == 4
    assert StockMovement.objects.filter(kind=MovementKind.PURCHASE_IN, lot=lot).count() == 1
    p.refresh_from_db()
    assert p.lines.get(variant=variant2).position == 1
    row = ActivityLog.objects.get(action="stock.purchase_updated")
    assert row.data["lines"]["added"] == [
        {"variant_id": variant2.pk, "qty": 4, "unit_cost": "2.00"}
    ]


def test_add_a_duplicate_variant_is_422(owner, variant):
    p = receive(owner, (variant, 1, "1.00"))
    with pytest.raises(ValidationFailed) as exc:
        _edit(p, owner, lines=[*post_lines(p), LineEdit(None, variant.pk, 1, Decimal("1.00"))])
    assert "lines.1.variant" in exc.value.errors


def test_remove_an_unused_line(owner, variant, variant2):
    p = receive(owner, (variant, 3, "1.00"), (variant2, 2, "2.00"))
    first, second = post_lines(p)
    _edit(
        p,
        owner,
        lines=[LineEdit(first.line_id, variant.pk, 3, first.unit_cost, remove=True), second],
    )
    assert _on_hand(variant) == 0 and _on_hand(variant2) == 2
    lot = StockLot.objects.get(purchase_line_id=first.line_id)
    assert lot.voided_at and lot.qty_left == 0
    assert PurchaseLine.objects.get(pk=first.line_id).voided_at
    assert StockMovement.objects.get(kind=MovementKind.PURCHASE_FIX).on_hand_delta == -3
    # the same product can be added again afterwards
    p.refresh_from_db()
    _edit(p, owner, lines=[*post_lines(p), LineEdit(None, variant.pk, 1, Decimal("1.00"))])
    assert _on_hand(variant) == 1
    _consistent()


def test_remove_and_readd_same_variant_in_one_edit(owner, variant, variant2):
    p = receive(owner, (variant, 3, "1.00"), (variant2, 1, "1.00"))
    first, second = post_lines(p)
    _edit(
        p,
        owner,
        lines=[
            LineEdit(first.line_id, variant.pk, 3, first.unit_cost, remove=True),
            second,
            LineEdit(None, variant.pk, 5, Decimal("2.00")),
        ],
    )
    assert _on_hand(variant) == 5
    _consistent()


def test_remove_a_used_line_is_409(owner, variant, variant2):
    p = receive(owner, (variant, 3, "1.00"), (variant2, 2, "2.00"))
    _use(variant, 1)
    first, second = post_lines(p)
    with pytest.raises(LockedError):
        _edit(
            p,
            owner,
            lines=[LineEdit(first.line_id, variant.pk, 3, first.unit_cost, remove=True), second],
        )
    assert _on_hand(variant) == 2


def test_remove_and_readd_same_product_with_reserved_nets_out(owner, variant, variant2):
    p = receive(owner, (variant, 3, "1.00"), (variant2, 2, "2.00"))
    Counter.objects.filter(pk=variant.pk).update(reserved=3)  # every unit reserved
    first, second = post_lines(p)
    _edit(
        p,
        owner,
        lines=[
            LineEdit(first.line_id, variant.pk, 3, first.unit_cost, remove=True),
            second,
            LineEdit(None, variant.pk, 3, Decimal("1.50")),
        ],
    )
    assert _on_hand(variant) == 3
    # a smaller re-add still cuts one unit below what is reserved: refused
    live = [ln for ln in post_lines(p) if ln.variant_id == variant.pk]
    with pytest.raises(ShortStockError):
        _edit(
            p,
            owner,
            lines=[
                LineEdit(live[0].line_id, variant.pk, 3, live[0].unit_cost, remove=True),
                *[ln for ln in post_lines(p) if ln.variant_id != variant.pk],
                LineEdit(None, variant.pk, 2, Decimal("1.50")),
            ],
        )


def test_remove_into_reserved_is_409(owner, variant, variant2):
    p = receive(owner, (variant, 3, "1.00"), (variant2, 2, "2.00"))
    Counter.objects.filter(pk=variant.pk).update(reserved=1)
    first, second = post_lines(p)
    with pytest.raises(ShortStockError):
        _edit(
            p,
            owner,
            lines=[LineEdit(first.line_id, variant.pk, 3, first.unit_cost, remove=True), second],
        )
    assert _on_hand(variant) == 3


def test_removing_every_line_says_use_void(owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    (ln,) = post_lines(p)
    with pytest.raises(ValidationFailed) as exc:
        _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 3, ln.unit_cost, remove=True)])
    assert "lines" in exc.value.errors and _on_hand(variant) == 3


def test_date_change_moves_the_fifo_age_when_unused(owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    new = today() - timedelta(days=10)
    _edit(p, owner, date=new)
    assert lot_of(p, variant).received_on == new
    p.refresh_from_db()
    assert p.date == new


def test_date_change_with_a_used_lot_is_409(owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    _use(variant, 1)
    with pytest.raises(LockedError):
        _edit(p, owner, date=today() - timedelta(days=1))


def test_date_limits_apply_only_when_the_date_changes(owner, variant):
    old = today() - timedelta(days=365)
    p = receive(owner, (variant, 1, "1.00"), date=old)
    Purchase.objects.filter(pk=p.pk).update(date=old - timedelta(days=100))  # aged past the window
    _edit(p, owner, note="same date, still ok")
    with pytest.raises(ValidationFailed):
        _edit(p, owner, date=today() + timedelta(days=1))


def test_no_op_edit_writes_nothing(owner, variant):
    p = receive(owner, (variant, 3, "1.00"), note="n")
    p.refresh_from_db()
    before = p.updated_at
    logs = ActivityLog.objects.count()
    movements = StockMovement.objects.count()
    with pytest.raises(NothingChangedError):
        _edit(p, owner)
    p.refresh_from_db()
    assert p.updated_at == before
    assert ActivityLog.objects.count() == logs and StockMovement.objects.count() == movements


def test_stale_form_is_409(owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    kw = edit_kwargs(p)
    update_purchase(p.pk, actor=owner, **{**kw, "note": "first"})
    with pytest.raises(StaleEditError):
        update_purchase(p.pk, actor=owner, **{**kw, "note": "second"})
    assert Purchase.objects.get(pk=p.pk).note == "first"


def test_a_foreign_line_id_is_422_and_the_other_purchase_is_untouched(owner, variant, variant2):
    mine = receive(owner, (variant, 3, "1.00"))
    theirs = receive(owner, (variant2, 4, "2.00"))
    foreign = post_lines(theirs)[0]
    with pytest.raises(ValidationFailed) as exc:
        _edit(mine, owner, lines=[LineEdit(foreign.line_id, variant2.pk, 99, Decimal("9.00"))])
    assert "lines" in exc.value.errors
    assert _on_hand(variant2) == 4 and PurchaseLine.objects.get(pk=foreign.line_id).qty == 4
    assert _on_hand(variant) == 3


def test_missing_unknown_voided_or_duplicate_line_ids_are_422(owner, variant, variant2):
    p = receive(owner, (variant, 3, "1.00"), (variant2, 2, "2.00"))
    first, second = post_lines(p)
    for lines in (
        [first],  # a live line missing
        [first, second, LineEdit(first.line_id, variant.pk, 3, first.unit_cost)],  # duplicate id
        [first, LineEdit(second.line_id + 9999, variant2.pk, 2, second.unit_cost)],  # unknown
    ):
        with pytest.raises(ValidationFailed):
            _edit(p, owner, lines=lines)
    assert _on_hand(variant) == 3 and _on_hand(variant2) == 2


def test_changing_the_variant_of_a_line_is_422(owner, variant, variant2):
    p = receive(owner, (variant, 3, "1.00"))
    (ln,) = post_lines(p)
    with pytest.raises(ValidationFailed) as exc:
        _edit(p, owner, lines=[LineEdit(ln.line_id, variant2.pk, 3, ln.unit_cost)])
    assert "lines.0.variant" in exc.value.errors


def test_edit_a_voided_purchase_is_409(owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    from apps.stock.services.purchases import void_purchase

    p.refresh_from_db()
    void_purchase(p.pk, actor=owner, loaded_at=p.updated_at, reason="entered twice")
    with pytest.raises(LockedError):
        _edit(p, owner, note="x")


def test_bad_line_values_are_422(owner, variant):
    p = receive(owner, (variant, 3, "1.00"))
    (ln,) = post_lines(p)
    with pytest.raises(ValidationFailed) as exc:
        _edit(p, owner, lines=[LineEdit(ln.line_id, variant.pk, 0, Decimal("200000.00"))])
    assert {"lines.0.qty", "lines.0.unit_cost"} <= set(exc.value.errors)


def test_inactive_supplier_kept_when_unchanged_but_not_chosen(owner, variant, supplier):
    p = receive(owner, (variant, 1, "1.00"), supplier_id=supplier.pk)
    type(supplier).objects.filter(pk=supplier.pk).update(active=False)
    _edit(p, owner, note="still fine")
    other = type(supplier).objects.create(name="Altra", active=False)
    with pytest.raises(ValidationFailed):
        _edit(p, owner, supplier_id=other.pk)


# ---- who may edit, and when ---------------------------------------------------------------------


def test_author_window_boundary_at_24h(staff, variant, clock):
    t0 = timezone.make_aware(datetime(2026, 12, 10, 12, 0))
    p = receive(staff, (variant, 1, "1.00"), date=t0.date())
    set_created_at(p, t0)
    clock(t0 + timedelta(hours=23, minutes=59, seconds=59))
    assert _edit(p, staff, note="ok at 23:59:59").note == "ok at 23:59:59"
    clock(t0 + timedelta(hours=24))
    with pytest.raises(LockedError):
        _edit(p, staff, note="late")


def test_other_staff_denied_owner_may_edit_after_30_days(staff, owner, make_user, variant, clock):
    other = make_user("staff2@example.test", "staff")
    t0 = timezone.make_aware(datetime(2026, 11, 1, 9, 0))
    p = receive(staff, (variant, 1, "1.00"), date=t0.date())
    set_created_at(p, t0)
    clock(t0 + timedelta(hours=1))
    with pytest.raises(PermissionDeniedError):
        _edit(p, other, note="not mine")
    clock(t0 + timedelta(days=30))
    assert _edit(p, owner, note="owner fix").note == "owner fix"


def test_customer_and_none_refused_and_demoted_owner_is_staff(owner, customer, variant, staff):
    p = receive(staff, (variant, 1, "1.00"))
    for actor in (None, customer):
        with pytest.raises(PermissionDeniedError):
            _edit(p, actor, note="x")
    type(owner).objects.filter(pk=owner.pk).update(role="staff", is_staff=False)
    set_created_at(p, timezone.now() - timedelta(days=3))
    with pytest.raises(PermissionDeniedError):  # `owner` object is stale; the DB role wins
        _edit(p, owner, note="x")


def test_lines_per_purchase_are_capped_including_voided(owner, variant, make_product, settings):
    settings.STOCK_PURCHASE_MAX_LINES = 1  # cap = 3 rows in total
    others = [make_product(f"Fiore {i}").variants.get() for i in range(3)]
    p = receive(owner, (variant, 1, "1.00"))
    current = variant
    for nxt in others[:2]:  # replace the only line twice: 3 rows, 2 voided
        (line,) = post_lines(p)
        _edit(
            p,
            owner,
            lines=[
                LineEdit(line.line_id, current.pk, 1, line.unit_cost, remove=True),
                LineEdit(None, nxt.pk, 1, Decimal("1.00")),
            ],
        )
        current = nxt
    assert p.lines.count() == 3
    assert sorted(p.lines.values_list("position", flat=True)) == [0, 1, 2]
    (line,) = post_lines(p)
    with pytest.raises(ValidationFailed) as exc:
        _edit(
            p,
            owner,
            lines=[
                LineEdit(line.line_id, current.pk, 1, line.unit_cost, remove=True),
                LineEdit(None, others[2].pk, 1, Decimal("1.00")),
            ],
        )
    assert "lines" in exc.value.errors and p.lines.count() == 3
