"""plan-012 A1: the DB guards of returns (orders 0012). Every CHECK and trigger is shown refusing
with raw writes, and the legal moves of the services are shown passing."""

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.orders.models import (
    CustomerReturn,
    CustomerReturnLine,
    MoneyFormKey,
    Order,
    OrderCredit,
    OrderLine,
    Payment,
    ReturnLineCost,
    ReturnRefund,
    ReturnStatus,
)
from apps.shop.models import ShopSettings

from .factories import make_line, make_order, make_payment

pytestmark = pytest.mark.django_db
D = Decimal


def sql(statement: str, params: list | None = None) -> None:
    with connection.cursor() as cur:
        cur.execute(statement, params or [])


def refused(statement: str, params: list | None = None, *, match: str | None = None) -> None:
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        sql(statement, params)


def refused_fn(fn, *, match: str | None = None) -> None:
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        fn()


def commit_fails(action, *, match: str | None = None) -> None:
    """The deferred triggers fire here as they would at COMMIT."""
    try:
        with pytest.raises(IntegrityError, match=match), transaction.atomic():
            action()
            sql("SET CONSTRAINTS ALL IMMEDIATE")
    finally:
        sql("SET CONSTRAINTS ALL DEFERRED")


def commit_ok() -> None:
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql("SET CONSTRAINTS ALL DEFERRED")


@dataclass
class Sale:
    order: Order
    line: OrderLine
    cash: Payment
    paypal: Payment


def sale(variant, *, qty: int = 2) -> Sale:
    order = make_order()
    line = make_line(order, variant, qty=qty)
    cash = make_payment(order, amount=D("20.00"))
    paypal = make_payment(
        order,
        method="paypal",
        amount=D("35.90"),
        paypal_capture_id=f"CAP{uuid.uuid4().hex[:20]}",
        verified_at=timezone.now(),
    )
    return Sale(order, line, cash, paypal)


def new_return(order: Order, **kw) -> CustomerReturn:
    values = {
        "order": order,
        "status": "approved",
        "origin": "portal",
        "reason": "other",
        "entry_key": uuid.uuid4(),
    }
    values.update(kw)
    return CustomerReturn.objects.create(**values)


def add_line(ret: CustomerReturn, line: OrderLine, **kw) -> CustomerReturnLine:
    values = {
        "customer_return": ret,
        "order_line": line,
        "variant_id": line.variant_id,
        "qty": line.qty,
    }
    values.update(kw)
    return CustomerReturnLine.objects.create(**values)


def receive(ret: CustomerReturn, rline: CustomerReturnLine, back: int = 2) -> None:
    value = D("25.00") * back
    CustomerReturnLine.objects.filter(pk=rline.pk).update(
        qty_restock=back, qty_damaged=0, first_unit=1 if back else None, value=value
    )
    CustomerReturn.objects.filter(pk=ret.pk).update(
        status="received", goods_value=value, received_at=timezone.now()
    )


def refund_row(source: Payment, amount: str) -> Payment:
    extra = {}
    if source.method == "paypal":
        extra["paypal_refund_id"] = f"REF{uuid.uuid4().hex[:20]}"
    return make_payment(
        source.order,
        kind="refund",
        method=source.method,
        amount=D(amount),
        related_payment=source,
        **extra,
    )


def paypal_part(ret: CustomerReturn, source: Payment, amount: str = "30.00", **kw) -> ReturnRefund:
    values = {
        "customer_return": ret,
        "kind": "paypal",
        "source_payment": source,
        "amount": D(amount),
    }
    values.update(kw)
    return ReturnRefund.objects.create(**values)


def manual_part(ret: CustomerReturn, source: Payment, amount: str = "20.00") -> ReturnRefund:
    return ReturnRefund.objects.create(
        customer_return=ret,
        kind="manual",
        source_payment=source,
        amount=D(amount),
        status="completed",
        refund_payment=refund_row(source, amount),
    )


def start_refund_of(ret: CustomerReturn, status: str, total: str = "50.00") -> None:
    CustomerReturn.objects.filter(pk=ret.pk).update(status=status, refund_total=D(total))


def in_state(variant, status: str) -> tuple[Sale, CustomerReturn]:
    """A return walked to `status` along legal moves only."""
    s = sale(variant)
    first = "requested" if status in ("requested", "rejected") else "approved"
    ret = new_return(s.order, status=first)
    rline = add_line(ret, s.line)
    if status == "rejected":
        CustomerReturn.objects.filter(pk=ret.pk).update(status="rejected", decision_reason="no")
    if status in ("received", "refunding", "refunded", "closed"):
        receive(ret, rline)
    if status == "refunding":
        paypal_part(ret, s.paypal)
        start_refund_of(ret, "refunding")
    if status == "refunded":
        manual_part(ret, s.cash)
        start_refund_of(ret, "refunded")
    if status == "closed":
        CustomerReturn.objects.filter(pk=ret.pk).update(status="closed", decision_reason="x")
    commit_ok()
    ret.refresh_from_db()
    return s, ret


# ---- the return ----------------------------------------------------------------------------------
def test_number_and_one_per_year_format(variant):
    a, b = new_return(sale(variant).order), new_return(sale(variant).order)
    a.refresh_from_db()
    b.refresh_from_db()
    year = timezone.localdate().year
    assert a.number.startswith(f"RES-{year}-") and len(a.number) >= len("RES-2026-000001")
    assert int(b.number.split("-")[2]) == int(a.number.split("-")[2]) + 1


def test_a_return_starts_requested_or_approved_without_money(variant):
    order = sale(variant).order
    for status in ("rejected", "received", "refunding", "refunded", "closed"):
        refused_fn(
            lambda status=status: new_return(
                order, status=status, decision_reason="x", goods_value=1, refund_total=1
            ),
            match="starts as requested or approved",
        )
    for money in (
        {"goods_value": D("1")},
        {"refund_total": D("1")},
        {"shipping_refund": D("1")},
        {"adjust_reason": "x"},
    ):
        refused_fn(lambda money=money: new_return(order, **money), match="no money yet")
    new_return(order, status="requested")


LEGAL = {
    ("requested", "approved"),
    ("requested", "rejected"),
    ("approved", "received"),
    ("approved", "rejected"),
    ("received", "refunding"),
    ("received", "refunded"),
    ("received", "closed"),
    ("refunding", "refunded"),
    ("refunding", "closed"),
}


@pytest.mark.parametrize("start", ReturnStatus.values)
def test_the_status_graph(variant, start):
    _s, ret = in_state(variant, start)
    for target in ReturnStatus.values:
        if target == start:
            continue
        extra = ""
        if (start, target) == ("approved", "received"):
            extra = ", goods_value = 0"
        if start == "received" and target in ("refunding", "refunded"):
            extra = ", refund_total = 1"
        statement = (
            "UPDATE orders_customerreturn SET status = %s, decision_reason ="  # noqa: S608
            f" CASE WHEN decision_reason = '' THEN 'r' ELSE decision_reason END{extra}"
            " WHERE id = %s"
        )
        if (start, target) in LEGAL:
            with pytest.raises(Rollback), transaction.atomic():
                sql(statement, [target, ret.pk])
                raise Rollback
        else:
            refused(statement, [target, ret.pk], match="status cannot move")


class Rollback(Exception):
    pass


def test_identity_is_frozen_and_returns_are_never_deleted(variant):
    _s, ret = in_state(variant, "approved")
    other = sale(variant).order
    for column, value in (
        ("number", "RES-2000-000001"),
        ("order_id", other.pk),
        ("origin", "customer"),
        ("reason", "damaged"),
        ("entry_key", uuid.uuid4()),
        ("created_at", timezone.now()),
        ("outside_window", True),
        ("non_returnable", True),
        ("exception_reason", "late"),
    ):
        refused(
            f"UPDATE orders_customerreturn SET {column} = %s WHERE id = %s",  # noqa: S608
            [value, ret.pk],
            match="frozen",
        )
    refused("DELETE FROM orders_customerreturn WHERE id = %s", [ret.pk])


def test_money_is_set_once_by_its_own_step(variant):
    _s, ret = in_state(variant, "approved")
    refused_fn(
        lambda: CustomerReturn.objects.filter(pk=ret.pk).update(goods_value=D("1")),
        match="goods_value is set once",
    )
    refused_fn(
        lambda: CustomerReturn.objects.filter(pk=ret.pk).update(refund_total=D("1")),
        match="refund money",
    )
    _s, got = in_state(variant, "received")
    refused_fn(
        lambda: CustomerReturn.objects.filter(pk=got.pk).update(goods_value=D("1")),
        match="goods_value is set once",
    )
    refused_fn(
        lambda: CustomerReturn.objects.filter(pk=got.pk).update(shipping_refund=D("1")),
        match="refund money",
    )
    CustomerReturn.objects.filter(pk=got.pk).update(
        refund_total=D("55.90"), shipping_refund=D("5.90"), adjust_reason="why"
    )
    for change in ({"refund_total": D("1")}, {"shipping_refund": 0}, {"adjust_reason": ""}):
        refused_fn(
            lambda change=change: CustomerReturn.objects.filter(pk=got.pk).update(**change),
            match="refund money",
        )


def test_reasons_are_kept_and_notes_can_only_be_erased(variant):
    s = sale(variant)
    ret = new_return(s.order, status="requested", customer_note="mine", staff_note="theirs")
    mine = CustomerReturn.objects.filter(pk=ret.pk)
    refused_fn(lambda: mine.update(customer_note="other"), match="customer note")
    refused_fn(lambda: mine.update(staff_note="other"), match="staff note")
    mine.update(customer_note="", staff_note="")
    mine.update(status="approved")
    rline = add_line(ret, s.line)
    receive(ret, rline)
    mine.update(status="closed", decision_reason="gave up")
    mine.update(customer_note="", staff_note="")  # erasing a final return is allowed
    refused_fn(lambda: mine.update(decision_reason="better"), match="written once")


def test_the_receive_step_may_write_the_staff_note(variant):
    s = sale(variant)
    ret = new_return(s.order, staff_note="at the counter")
    rline = add_line(ret, s.line)
    CustomerReturnLine.objects.filter(pk=rline.pk).update(
        qty_restock=2, qty_damaged=0, first_unit=1, value=D("50.00")
    )
    CustomerReturn.objects.filter(pk=ret.pk).update(
        status="received", goods_value=D("50.00"), staff_note="box was open"
    )
    commit_ok()


@pytest.mark.parametrize(
    "values",
    [
        {"status": "lost"},
        {"origin": "phone"},
        {"reason": "bored"},
        {"outside_window": True},
        {"non_returnable": True, "exception_reason": "  "},
    ],
)
def test_return_checks_on_insert(variant, values):
    order = sale(variant).order
    refused_fn(lambda: new_return(order, **values))


def test_exception_needs_a_reason(variant):
    new_return(sale(variant).order, outside_window=True, exception_reason="regular customer")


def test_final_states_need_a_reason_and_money(variant):
    _s, ret = in_state(variant, "requested")
    mine = CustomerReturn.objects.filter(pk=ret.pk)
    refused_fn(lambda: mine.update(status="rejected"), match="ord_return_decision_reason")
    _s, got = in_state(variant, "received")
    mine = CustomerReturn.objects.filter(pk=got.pk)
    refused_fn(lambda: mine.update(status="closed"), match="ord_return_decision_reason")
    refused_fn(lambda: mine.update(status="refunding"), match="ord_return_refund_total")
    _s, approved = in_state(variant, "approved")
    refused_fn(
        lambda: CustomerReturn.objects.filter(pk=approved.pk).update(status="received"),
        match="ord_return_goods_value",
    )
    refused_fn(lambda: mine.update(refund_total=D("-1.00")), match="ord_return_money_ranges")


def test_one_open_customer_request_per_order(variant):
    order = sale(variant).order
    first = new_return(order, origin="customer", status="requested")
    refused_fn(
        lambda: new_return(order, origin="customer", status="requested"),
        match="ord_return_one_open_request",
    )
    new_return(order, origin="portal")  # staff may still make one
    CustomerReturn.objects.filter(pk=first.pk).update(status="rejected", decision_reason="no")
    new_return(order, origin="customer", status="requested")


def test_one_refunding_return_per_order(variant):
    s = sale(variant)
    a, b = new_return(s.order), new_return(s.order)
    for ret in (a, b):
        receive(ret, add_line(ret, s.line, qty=1), back=1)
        paypal_part(ret, s.paypal, "10.00")
    start_refund_of(a, "refunding", "10.00")
    refused_fn(lambda: start_refund_of(b, "refunding", "10.00"), match="one_refunding")


def test_entry_key_is_unique(variant):
    key = uuid.uuid4()
    new_return(sale(variant).order, entry_key=key)
    refused_fn(lambda: new_return(sale(variant).order, entry_key=key))


# ---- return lines --------------------------------------------------------------------------------
def test_lines_belong_to_the_order_and_variant(variant, variant2):
    s, other = sale(variant), sale(variant)
    ret = new_return(s.order)
    refused_fn(lambda: add_line(ret, other.line), match="does not belong")
    refused_fn(lambda: add_line(ret, s.line, variant_id=variant2.pk), match="does not belong")
    refused_fn(
        lambda: add_line(ret, s.line, qty_restock=1, qty_damaged=0, value=1, first_unit=1),
        match="not received yet",
    )
    add_line(ret, s.line)
    refused_fn(lambda: add_line(ret, s.line), match="ord_returnline_one_per_line")


@pytest.mark.parametrize("qty", [0, 1000])
def test_line_qty_range(variant, qty):
    s = sale(variant)
    ret = new_return(s.order)
    refused_fn(lambda: add_line(ret, s.line, qty=qty))


@pytest.mark.parametrize("status", ["rejected", "received"])
def test_lines_are_added_only_while_requested_or_approved(variant, status):
    s, ret = in_state(variant, status)
    other = make_line(s.order, variant, qty=1)
    refused_fn(lambda: add_line(ret, other), match="only to a requested or approved")


def test_a_line_is_received_once_and_nothing_else_changes(variant):
    s = sale(variant)
    ret = new_return(s.order, status="requested")
    rline = add_line(ret, s.line)
    mine = CustomerReturnLine.objects.filter(pk=rline.pk)
    got = {"qty_restock": 1, "qty_damaged": 1, "first_unit": 1, "value": D("50.00")}
    refused_fn(lambda: mine.update(**got), match="received once")  # not approved yet
    CustomerReturn.objects.filter(pk=ret.pk).update(status="approved")
    refused_fn(lambda: mine.update(qty=1), match="only the receive columns")
    refused_fn(lambda: mine.update(position=3), match="only the receive columns")
    for bad, name in (
        ({**got, "qty_restock": 2}, "ord_returnline_received"),  # more than asked
        ({"qty_restock": 1}, "ord_returnline_"),  # half of the columns
        ({**got, "first_unit": None}, "ord_returnline_first_unit_set"),
        ({**got, "first_unit": 0}, "ord_returnline_first_unit"),
        ({**got, "value": D("-1")}, "ord_returnline_value_range"),
    ):
        refused_fn(lambda bad=bad: mine.update(**bad), match=name)
    mine.update(**got)
    for change in ({"qty_restock": 0}, {"value": D("1")}, {"first_unit": 2}):
        refused_fn(lambda change=change: mine.update(**change), match="received once")
    refused("DELETE FROM orders_customerreturnline WHERE id = %s", [rline.pk])


def test_a_line_with_nothing_received_keeps_no_first_unit(variant):
    s = sale(variant)
    ret = new_return(s.order)
    rline = add_line(ret, s.line)
    CustomerReturnLine.objects.filter(pk=rline.pk).update(qty_restock=0, qty_damaged=0, value=0)


def test_units_in_returns_never_exceed_the_units_sold(variant):
    s = sale(variant, qty=3)
    first = new_return(s.order)
    rline = add_line(first, s.line, qty=2)
    add_line(new_return(s.order), s.line, qty=1)
    commit_ok()
    commit_fails(lambda: add_line(new_return(s.order), s.line, qty=1), match="units in returns")
    # received units count, not the asked ones; a rejected return counts nothing
    receive(first, rline, back=1)
    third = new_return(s.order)
    add_line(third, s.line, qty=1)
    commit_ok()
    CustomerReturn.objects.filter(pk=third.pk).update(status="rejected", decision_reason="no")
    add_line(new_return(s.order), s.line, qty=1)
    commit_ok()


# ---- refund parts --------------------------------------------------------------------------------
def test_parts_only_while_received(variant):
    for status in ("requested", "approved", "refunding", "refunded", "closed", "rejected"):
        s, ret = in_state(variant, status)
        refused_fn(
            lambda ret=ret, s=s: paypal_part(ret, s.paypal, "1.00"),
            match="only while the return is received",
        )


def test_part_source_matches_order_and_kind(variant):
    s, ret = in_state(variant, "received")
    other = sale(variant)
    refused_fn(lambda: paypal_part(ret, other.paypal), match="not a matching payment")
    refused_fn(lambda: paypal_part(ret, s.cash), match="not a matching payment")
    refused_fn(lambda: manual_part(ret, s.paypal), match="not a matching payment")
    refused_fn(
        lambda: paypal_part(ret, refund_row(s.paypal, "1.00")), match="not a matching payment"
    )
    refused_fn(lambda: paypal_part(ret, None), match="ord_returnpart_source")


def test_part_insert_states_and_links(variant):
    s, ret = in_state(variant, "received")
    refused_fn(
        lambda: paypal_part(
            ret, s.paypal, status="completed", refund_payment=refund_row(s.paypal, "30.00")
        ),
        match="starts pending",
    )
    refused_fn(
        lambda: paypal_part(ret, s.cash, kind="manual"),
        match="starts pending",
    )
    refused_fn(
        lambda: paypal_part(ret, s.cash, kind="manual", status="completed"),
        match="ord_returnpart_completed_paid",
    )
    refused_fn(
        lambda: paypal_part(
            ret,
            s.cash,
            kind="manual",
            status="completed",
            refund_payment=refund_row(s.paypal, "1.00"),  # refunds another row
        ),
        match="does not refund the source",
    )
    refused_fn(
        lambda: paypal_part(ret, s.paypal, refund_payment=refund_row(s.paypal, "30.00")),
        match="only a completed part",
    )
    refused_fn(lambda: paypal_part(ret, s.paypal, "0.00"), match="ord_returnpart_amount")
    credit = OrderCredit.objects.create(order=s.order, amount=D("5.00"), reason="return")
    foreign = OrderCredit.objects.create(order=sale(variant).order, amount=D("1"), reason="return")
    refused_fn(
        lambda: paypal_part(ret, None, "5.00", kind="credit", status="completed", credit=foreign),
        match="another order",
    )
    refused_fn(
        lambda: paypal_part(
            ret,
            None,
            "5.00",
            kind="credit",
            status="completed",
            refund_payment=refund_row(s.cash, "5.00"),
        )
    )
    paypal_part(ret, None, "5.00", kind="credit", status="completed", credit=credit)
    paypal_part(ret, s.paypal)
    refused_fn(lambda: paypal_part(ret, s.paypal, "1.00"), match="ord_returnpart_one_per_source")
    manual_part(ret, s.cash)


def test_part_moves_and_frozen_columns(variant):
    s, ret = in_state(variant, "received")
    part = paypal_part(ret, s.paypal)
    mine = ReturnRefund.objects.filter(pk=part.pk)
    for change in ({"amount": D("1")}, {"kind": "manual"}, {"source_payment": s.cash}):
        refused_fn(lambda change=change: mine.update(**change), match="frozen")
    refused("DELETE FROM orders_returnrefund WHERE id = %s", [part.pk])
    refused_fn(lambda: mine.update(status="dropped", drop_reason="x"), match="cannot move")
    mine.update(status="failed")
    mine.update(status="pending")
    mine.update(status="failed")
    refused_fn(lambda: mine.update(status="dropped"), match="ord_returnpart_dropped")
    mine.update(status="dropped", drop_reason="dispute")
    refused_fn(lambda: mine.update(status="pending"), match="cannot move")
    refused_fn(lambda: mine.update(status="failed"), match="cannot move")
    refused_fn(lambda: mine.update(status="completed"), match="ord_returnpart_completed_paid")
    row, spare = refund_row(s.paypal, "30.00"), refund_row(s.paypal, "1.00")
    mine.update(status="completed", refund_payment=row)  # PayPal completed late
    refused_fn(lambda: mine.update(refund_payment=spare), match="set once")
    refused_fn(lambda: mine.update(refund_payment=None), match="set once")
    refused_fn(lambda: mine.update(status="failed"), match="cannot move")


def test_refunding_then_refunded_at_commit(variant):
    s, ret = in_state(variant, "received")
    commit_fails(lambda: start_refund_of(ret, "refunding"), match="without a refund part")
    part = paypal_part(ret, s.paypal)
    commit_fails(lambda: start_refund_of(ret, "refunded"), match="refunded needs")
    start_refund_of(ret, "refunding")
    commit_ok()
    mine = CustomerReturn.objects.filter(pk=ret.pk)
    commit_fails(lambda: mine.update(status="refunded"), match="refunded needs")
    ReturnRefund.objects.filter(pk=part.pk).update(status="failed")
    commit_fails(lambda: mine.update(status="refunded"), match="refunded needs")
    ReturnRefund.objects.filter(pk=part.pk).update(
        status="completed", refund_payment=refund_row(s.paypal, "30.00")
    )
    mine.update(status="refunded", finished_at=timezone.now())
    commit_ok()


def test_dropped_part_closes_and_a_late_completion_links_only(variant):
    s, ret = in_state(variant, "refunding")
    part = ReturnRefund.objects.get(customer_return=ret)
    ReturnRefund.objects.filter(pk=part.pk).update(status="failed")
    ReturnRefund.objects.filter(pk=part.pk).update(status="dropped", drop_reason="refused")
    CustomerReturn.objects.filter(pk=ret.pk).update(status="closed", decision_reason="refused")
    commit_ok()
    ReturnRefund.objects.filter(pk=part.pk).update(
        status="completed", refund_payment=refund_row(s.paypal, "30.00")
    )
    commit_ok()


def test_received_needs_every_line_and_the_right_goods_value(variant):
    s = sale(variant)
    ret = new_return(s.order)
    rline = add_line(ret, s.line)
    mine = CustomerReturn.objects.filter(pk=ret.pk)
    commit_fails(
        lambda: mine.update(status="received", goods_value=D("0")), match="every line must be"
    )
    CustomerReturnLine.objects.filter(pk=rline.pk).update(
        qty_restock=2, qty_damaged=0, first_unit=1, value=D("50.00")
    )
    commit_fails(
        lambda: mine.update(status="received", goods_value=D("49.99")), match="goods_value must"
    )
    mine.update(status="received", goods_value=D("50.00"))
    commit_ok()


# ---- cost rows, small changes, migration ---------------------------------------------------------
def test_cost_rows_are_append_only_and_one_per_line(variant):
    _s, ret = in_state(variant, "received")
    rline = ret.lines.get()
    row = ReturnLineCost.objects.create(
        return_line=rline, cost_reversed=D("10.00"), value_weight=D("50.00")
    )
    refused("UPDATE orders_returnlinecost SET cost_reversed = 1 WHERE id = %s", [row.pk])
    refused("DELETE FROM orders_returnlinecost WHERE id = %s", [row.pk])
    refused_fn(
        lambda: ReturnLineCost.objects.create(return_line=rline, cost_reversed=0, value_weight=0)
    )


def test_return_refund_form_key_action(variant):
    order = sale(variant).order
    MoneyFormKey.objects.create(
        key=uuid.uuid4(), order=order, action=MoneyFormKey.Action.RETURN_REFUND
    )


def test_return_window_days_is_1_to_365():
    row, _ = ShopSettings.objects.get_or_create(pk=1)
    assert row.return_window_days == 30
    for value in (0, 366):
        refused(
            "UPDATE shop_shopsettings SET return_window_days = %s WHERE id = 1",
            [value],
            match="shop_settings_return_window_range",
        )
    ShopSettings.objects.filter(pk=1).update(return_window_days=365)


@pytest.mark.django_db(transaction=True)
def test_0012_reverses_on_an_empty_table_and_comes_back():
    try:
        call_command("migrate", "orders", "0011", verbosity=0)
    finally:
        # Every app: stock 0013 and payments 0003 were unapplied with it.
        call_command("migrate", verbosity=0)
    with connection.cursor() as cur:
        cur.execute("SELECT orders_return_next_number()")
        assert cur.fetchone()[0].startswith("RES-")


@pytest.mark.django_db(transaction=True)
def test_0012_reverse_refuses_while_a_return_exists(variant):
    with transaction.atomic():
        ret = new_return(sale(variant).order)
    try:
        with pytest.raises(RuntimeError, match="returns exist"):
            call_command("migrate", "orders", "0011", verbosity=0)
    finally:
        call_command("migrate", verbosity=0)
    assert CustomerReturn.objects.filter(pk=ret.pk).exists()


# ---- orders 0013: the hardening of review fix round 1 --------------------------------------------
def test_a_paypal_part_takes_only_a_paypal_refund_row(variant):
    s, ret = in_state(variant, "refunding")
    part = ReturnRefund.objects.get(customer_return=ret)
    by_hand = make_payment(
        s.order, kind="refund", method="cash", amount=D("30.00"), related_payment=s.paypal
    )
    refused_fn(
        lambda: ReturnRefund.objects.filter(pk=part.pk).update(
            status="completed", refund_payment=by_hand
        ),
        match="needs a PayPal refund row",
    )


def test_a_closed_return_has_no_open_part(variant):
    _s, ret = in_state(variant, "refunding")
    part = ReturnRefund.objects.get(customer_return=ret)
    mine = CustomerReturn.objects.filter(pk=ret.pk)
    for status in ("pending", "failed"):
        ReturnRefund.objects.filter(pk=part.pk).update(status=status)
        commit_fails(
            lambda: mine.update(status="closed", decision_reason="x"), match="open refund part"
        )


def test_the_audit_columns_are_written_once(variant, owner, staff):
    _s, ret = in_state(variant, "refunding")
    mine = CustomerReturn.objects.filter(pk=ret.pk)
    now, later = timezone.now(), timezone.now() + timedelta(days=1)
    for column, first, second in (
        ("approved_at", now, later),
        ("approved_by", owner, staff),
        ("received_by", owner, staff),
        ("finished_at", now, later),
        ("decided_by", owner, staff),
    ):
        mine.filter(**{f"{column}__isnull": True}).update(**{column: first})
        for other in (second, None):
            refused_fn(
                lambda column=column, other=other: mine.update(**{column: other}),
                match="written once",
            )
    refused_fn(lambda: mine.update(received_at=later), match="written once")
    part = ReturnRefund.objects.filter(customer_return=ret)
    part.update(status="failed")
    part.update(status="dropped", drop_reason="refused", finished_at=now)
    refused_fn(lambda: part.update(drop_reason="other"), match="written once")
    refused_fn(lambda: part.update(finished_at=later), match="written once")


@pytest.mark.django_db(transaction=True)
def test_0013_reverses_to_the_0012_functions_and_comes_back():
    def guard() -> str:
        with connection.cursor() as cur:
            cur.execute("SELECT pg_get_functiondef('orders_returnrefund_guard'::regproc)")
            return cur.fetchone()[0]

    assert "needs a PayPal refund row" in guard()
    try:
        call_command("migrate", "orders", "0012", verbosity=0)
        assert "needs a PayPal refund row" not in guard()
    finally:
        call_command("migrate", verbosity=0)
    assert "needs a PayPal refund row" in guard()
