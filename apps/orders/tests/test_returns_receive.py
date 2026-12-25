"""plan-012 A3b: receive and check. Goods go back to the sold lot or to the damaged list, the
value is frozen, nothing is paid."""

from decimal import Decimal

import pytest

from apps.accounts.models import User
from apps.notify.models import NotificationOutbox
from apps.orders.errors import (
    PermissionDeniedError,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import CustomerReturnLine, OrderEvent, Payment
from apps.orders.services import returns_receive
from apps.orders.services.returns_receive import receive_return
from apps.stock import errors as stock_errors
from apps.stock.models import DamagedLot, StockMovement, VariantStock

from .return_helpers import delivered_online, make_return, receive
from .svc import assert_stock_ok

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def order(owner, staff, variant):
    return delivered_online(owner, staff, variant, qty=3)


def line_id(ret):
    return CustomerReturnLine.objects.get(customer_return=ret).pk


def stock(variant):
    row = VariantStock.objects.get(variant=variant)
    return row.on_hand, row.damaged


def test_back_to_stock_and_damaged(order, staff, owner, variant):
    ret = make_return(order, staff, qty=3, note="box torn")[0]
    from apps.orders.services.returns import approve_return

    approve_return(ret.pk, actor=owner, expected_status="requested")
    before = stock(variant)
    money = Payment.objects.count()
    done = receive_return(ret.pk, actor=staff, counts={line_id(ret): (1, 1)}, note="one broken")
    assert (done.status, done.goods_value, done.received_by_id) == (
        "received",
        D("50.00"),
        staff.pk,
    )
    assert done.received_at and done.staff_note == "box torn | one broken"
    line = CustomerReturnLine.objects.get(customer_return=ret)
    assert (line.qty_restock, line.qty_damaged, line.first_unit, line.value) == (
        1,
        1,
        1,
        D("50.00"),
    )
    assert stock(variant) == (before[0] + 1, before[1] + 1)
    assert DamagedLot.objects.get().note == ret.number
    assert set(StockMovement.objects.filter(customer_return_line_id=line.pk).values_list(
        "note", flat=True
    )) == {ret.number}  # fmt: skip
    event = OrderEvent.objects.get(type="return_received")
    assert event.data == {"return_id": ret.pk, "number": ret.number, "back": 1, "damaged": 1}
    assert NotificationOutbox.objects.filter(dedupe_key__startswith="return-ready:").exists()
    assert Payment.objects.count() == money
    assert_stock_ok()


def test_the_creation_note_stays_without_a_receive_note(order, owner):
    ret = make_return(order, owner, note="keep me")[0]
    assert receive(ret, owner).staff_note == "keep me"


def test_a_second_return_takes_the_next_units(order, owner):
    first = receive(make_return(order, owner, qty=2)[0], owner, back=1)
    second = receive(make_return(order, owner, qty=2)[0], owner, back=2)
    units = [CustomerReturnLine.objects.get(customer_return=r).first_unit for r in (first, second)]
    assert units == [1, 2]
    assert first.goods_value + second.goods_value == D("75.00")
    assert_stock_ok()


@pytest.mark.parametrize(
    ("counts", "field"),
    [((0, 0), "lines"), ((2, 1), "qty"), ((-1, 1), "qty"), (None, "qty")],
)
def test_bad_counts(order, owner, counts, field):
    ret = make_return(order, owner, qty=2)[0]
    given = {} if counts is None else {line_id(ret): counts}
    with pytest.raises(ValidationFailed) as e:
        receive_return(ret.pk, actor=owner, counts=given)
    assert any(key.endswith(field) for key in e.value.errors), e.value.errors


def test_a_line_of_another_return_is_refused(order, owner):
    ret = make_return(order, owner)[0]
    with pytest.raises(ValidationFailed):
        receive_return(ret.pk, actor=owner, counts={line_id(ret): (1, 0), 10**9: (1, 0)})


def test_repeat_stale_and_wrong_status(order, staff, owner, variant):
    ret = make_return(order, staff)[0]
    with pytest.raises(StaleOrder):
        receive_return(ret.pk, actor=staff, counts={line_id(ret): (1, 0)})
    with pytest.raises(TransitionRefused):
        receive_return(
            ret.pk, actor=staff, counts={line_id(ret): (1, 0)}, expected_status="requested"
        )
    mine = make_return(order, owner)[0]
    receive(mine, staff)
    before = stock(variant)
    assert receive(mine, staff).status == "received"
    assert stock(variant) == before
    assert OrderEvent.objects.filter(type="return_received").count() == 1


def test_who_may_receive(order, owner, customer):
    ret = make_return(order, owner)[0]
    with pytest.raises(PermissionDeniedError):
        receive_return(ret.pk, actor=customer, counts={line_id(ret): (1, 0)})
    User.objects.filter(pk=owner.pk).update(email=order.email)
    owner.refresh_from_db()
    with pytest.raises(PermissionDeniedError):
        receive_return(ret.pk, actor=owner, counts={line_id(ret): (1, 0)})


@pytest.mark.parametrize(
    ("raised", "expected", "text"),
    [
        (stock_errors.ShortStockError("x", variant_id=1, available=0), StaleOrder, "meanwhile"),
        (stock_errors.LockedError("x"), TransitionRefused, "voided"),
        (stock_errors.ValidationFailed("x"), TransitionRefused, "no longer"),
    ],
)
def test_no_stock_error_reaches_the_caller(order, owner, monkeypatch, raised, expected, text):
    ret = make_return(order, owner)[0]

    def boom(*args, **kwargs):
        raise raised

    monkeypatch.setattr(returns_receive, "take_back", boom)
    with pytest.raises(expected) as e:
        receive(ret, owner)
    assert text in str(e.value)
    ret.refresh_from_db()
    assert ret.status == "approved"
    assert CustomerReturnLine.objects.get(customer_return=ret).qty_restock is None
