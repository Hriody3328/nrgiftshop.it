"""plan-012 A3b: the refund parts, the PayPal callbacks, the owner's exits and the finish."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.selectors import customer_level
from apps.notify.models import NotificationOutbox
from apps.orders import hooks, owner_selectors
from apps.orders.errors import (
    PaymentInFlight,
    PaymentRefused,
    PermissionDeniedError,
    StaleOrder,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.insight_selectors import Window
from apps.orders.models import (
    Order,
    OrderCredit,
    OrderEvent,
    Payment,
    ReturnLineCost,
    ReturnRefund,
    TaxFreeRecord,
)
from apps.orders.selectors import balance
from apps.orders.services import ledger, lifecycle, returns_receive, returns_refund, tax_free
from apps.orders.services._common import lock_order
from apps.orders.services.returns_refund import close_return, drop_paypal_part
from apps.shop.models import ShopSettings
from apps.stock import errors as stock_errors

from .return_helpers import (
    attempt,
    counter_sale,
    delivered_online,
    fail,
    gate_row,
    make_return,
    no_paypal,
    paypal_delivered,
    receive,
    received_return,
    refund,
    rows_of,
    settle,
)
from .svc import assert_stock_ok, confirmed_c_express, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def order(owner, staff, variant):
    """3 x 25.00, paid in cash at the counter (one payment row of 75.00)."""
    return delivered_online(owner, staff, variant, qty=3)


def cash(order):
    return rows_of(order, "cash")[0]


def status_of(order):
    return Order.objects.get(pk=order.pk).status


def events(name):
    return OrderEvent.objects.filter(type=name)


def mails(template):
    return NotificationOutbox.objects.filter(template=template).count()


# --- manual refunds -------------------------------------------------------------------------------
def test_cash_refund_finishes_the_return(order, owner):
    ret = received_return(order, owner, qty=1)
    plan = refund(ret, owner, "25.00", {cash(order).pk: D("25.00")}, paypal_left=no_paypal)
    assert plan.paypal_parts == []
    ret.refresh_from_db()
    assert (ret.status, ret.refund_total, ret.shipping_refund) == (
        "refunded",
        D("25.00"),
        D("0.00"),
    )
    assert ret.finished_at and ret.decided_by_id == owner.pk
    part = ReturnRefund.objects.get()
    assert (part.kind, part.status, part.amount) == ("manual", "completed", D("25.00"))
    assert (part.refund_payment.kind, part.refund_payment.note) == (
        "refund",
        f"Return {ret.number}",
    )
    assert (part.credit.reason, part.credit.amount) == ("return", D("25.00"))
    b = balance(Order.objects.get(pk=order.pk))
    assert (b.balance, b.paid) == (0, D("50.00"))
    assert status_of(order) == "partially_returned"
    assert events("manual_refund").get().data["reason_code"] == "return"
    assert events("return_refunded").get().data["amount"] == "25.00"
    assert events("partially_returned").count() == 1
    assert mails("order_manual_refunded") == 0 and mails("order_return_refunded") == 1
    cost = ReturnLineCost.objects.get()
    assert (cost.cost_reversed, cost.value_weight) == (D("5.00"), D("25.00"))


def test_two_returns_make_the_order_returned_and_the_profit_net(order, owner):
    before = owner_selectors.owner_costs(order.pk)
    assert before["returns"] == [] and before["profit_net"] == before["profit_total"] == D("60.00")
    first = received_return(order, owner, qty=1)
    refund(first, owner, "25.00", {cash(order).pk: D("25.00")})
    second = received_return(order, owner, qty=2)
    refund(second, owner, "50.00", {cash(order).pk: D("50.00")})
    assert status_of(order) == "returned"
    assert events("returned").count() == 1
    costs = owner_selectors.owner_costs(order.pk)
    assert [r.revenue_reversed for r in costs["returns"]] == [D("25.00"), D("50.00")]
    assert costs["profit_total"] == D("60.00") and costs["profit_net"] == D("0.00")
    start = timezone.now() - timedelta(days=1)
    assert owner_selectors.profit_between(start, timezone.now() + timedelta(days=1)) == D("0.00")
    block = owner_selectors.return_costs_with_cost(second.pk)
    assert (block["back_to_stock"], block["at_risk"]) == (D("10.00"), D("0.00"))
    assert block["profit"].revenue_reversed == D("50.00")
    assert_stock_ok()


def test_a_counter_sale_can_be_returned(owner, staff, variant):
    order = counter_sale(owner, staff, variant, qty=2)
    ret = received_return(order, owner, qty=2, back=1, damaged=1)
    block = owner_selectors.return_costs_with_cost(ret.pk)
    assert (block["at_risk"], block["profit"]) == (D("5.00"), None)
    refund(ret, owner, "50.00", {cash(order).pk: D("50.00")})
    assert status_of(order) == "returned"


def test_credit_only_writes_off_the_unpaid_part(order, owner):
    row = cash(order)
    ledger.reverse_staff_payment(
        row.pk,
        amount=D("40.00"),
        reason="bounced",
        actor=owner,
        expected_balance=D("0.00"),
        expected_paid=D("75.00"),
        expected_row_left=D("75.00"),
        form_key=uuid.uuid4(),
    )
    ret = received_return(order, owner, qty=1)
    refund(ret, owner, "25.00", {})
    ret.refresh_from_db()
    part = ReturnRefund.objects.get()
    assert (ret.status, part.kind, part.amount) == ("refunded", "credit", D("25.00"))
    assert part.refund_payment_id is None and part.credit.reason == "return"
    assert balance(Order.objects.get(pk=order.pk)).balance == D("15.00")


def test_overpaid_is_refused(order, owner, staff):
    Payment.objects.create(order=order, kind="payment", method="cash", amount=D("1.00"))
    ret = received_return(order, owner, qty=1)
    with pytest.raises(PaymentRefused) as e:
        refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})
    assert "overpaid" in str(e.value)


def test_caps_and_the_allocation_sum(order, owner):
    ret = received_return(order, owner, qty=1)
    row = cash(order)
    for total, alloc in (
        ("25.00", {row.pk: D("24.00")}),
        ("25.00", {10**9: D("25.00")}),
        ("25.00", {}),
    ):
        with pytest.raises(ValidationFailed) as e:
            refund(ret, owner, total, alloc)
        assert "alloc" in e.value.errors
    with pytest.raises(PaymentRefused):
        refund(ret, owner, "76.00", {row.pk: D("76.00")}, adjust_reason="goodwill")
    # a correction in the money panel leaves less on the row
    ledger.reverse_staff_payment(
        row.pk,
        amount=D("60.00"),
        reason="mistake",
        actor=owner,
        expected_balance=D("0.00"),
        expected_paid=D("75.00"),
        expected_row_left=D("75.00"),
        form_key=uuid.uuid4(),
    )
    with pytest.raises(ValidationFailed):
        refund(ret, owner, "25.00", {row.pk: D("25.00")})
    assert not ReturnRefund.objects.exists() and status_of(order) == "delivered"


def test_the_second_return_cannot_take_more_than_is_left(order, owner):
    row = cash(order)
    first = received_return(order, owner, qty=1)
    refund(first, owner, "70.00", {row.pk: D("70.00")}, adjust_reason="goodwill")
    second = received_return(order, owner, qty=1)
    with pytest.raises(PaymentRefused):
        refund(second, owner, "25.00", {row.pk: D("25.00")}, adjust_reason="all of it")
    refund(second, owner, "5.00", {row.pk: D("5.00")})
    assert balance(Order.objects.get(pk=order.pk)).paid == 0
    # the goodwill top-up never reverses more revenue than the goods earned
    costs = owner_selectors.owner_costs(order.pk)
    assert [r.revenue_reversed for r in costs["returns"]] == [D("25.00"), D("5.00")]


def test_adjusting_needs_a_reason(order, owner):
    ret = received_return(order, owner, qty=1)
    with pytest.raises(ValidationFailed) as e:
        refund(ret, owner, "20.00", {cash(order).pk: D("20.00")})
    assert "adjust_reason" in e.value.errors
    refund(ret, owner, "20.00", {cash(order).pk: D("20.00")}, adjust_reason="scratched")
    ret.refresh_from_db()
    assert (ret.refund_total, ret.adjust_reason) == (D("20.00"), "scratched")


def test_replay_stale_and_roles(order, owner, staff):
    ret = received_return(order, owner, qty=1)
    alloc = {cash(order).pk: D("25.00")}
    with pytest.raises(PermissionDeniedError):
        refund(ret, staff, "25.00", alloc)
    with pytest.raises(StaleOrder):
        refund(ret, owner, "25.00", alloc, expected_paid=D("1.00"))
    with pytest.raises(StaleOrder):
        refund(ret, owner, "25.00", alloc, expected_goods_value=D("1.00"))
    key = uuid.uuid4()
    refund(ret, owner, "25.00", alloc, form_key=key)
    with pytest.raises(StaleOrder):
        refund(ret, owner, "25.00", alloc, form_key=key)
    other = received_return(order, owner, qty=1)
    with pytest.raises(StaleOrder):
        refund(other, owner, "25.00", alloc, form_key=key)
    assert ReturnRefund.objects.count() == 1


def test_the_money_panel_cannot_use_the_return_code(order, owner):
    with pytest.raises(ValidationFailed):
        ledger.record_manual_refund(
            cash(order).pk,
            amount=D("1.00"),
            reason="x",
            reason_code="return",
            actor=owner,
            expected_balance=D("0.00"),
            expected_paid=D("75.00"),
            expected_row_left=D("75.00"),
            form_key=uuid.uuid4(),
        )
    for status in ("delivered", "cancelling", "expired", "delivery_refused"):
        assert "return" not in ledger.allowed_refund_codes(status, D("10"), D("0"))


def test_the_delivery_fee_comes_back_only_for_a_shop_fault_and_once(owner, staff, variant):
    stock_up(owner, variant, 10)
    order = confirmed_c_express(owner, staff, variant)
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    lifecycle.ship(order, actor=staff)
    lifecycle.deliver(order, actor=staff)
    order.refresh_from_db()
    ret = received_return(order, owner, qty=2, reason="damaged")
    total = D("50.00") + order.shipping_fee
    assert order.shipping_fee > 0
    refund(ret, owner, total, {cash(order).pk: total}, shipping=True)
    ret.refresh_from_db()
    assert (ret.shipping_refund, ret.adjust_reason) == (order.shipping_fee, "")
    assert owner_selectors.owner_costs(order.pk)["returns"][0].revenue_reversed == D("50.00")
    assert status_of(order) == "returned"


def test_verified_stays_after_a_full_return(owner, staff, variant):
    order = delivered_online(owner, staff, variant, qty=1)
    buyer = order.user
    level = customer_level(buyer)
    ret = received_return(order, owner, qty=1)
    refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})
    buyer.refresh_from_db()
    assert status_of(order) == "returned" and customer_level(buyer) == level


def test_tax_free_gets_a_review_and_the_record_stays(owner, staff, variant):
    ShopSettings.objects.filter(pk=1).update(tax_free_min=D("20.00"))
    order = counter_sale(owner, staff, variant, qty=2)
    record = tax_free.add_tax_free(
        order, actor=staff, operator="Global Blue", form_number="TF-9001"
    ).record
    ret = received_return(order, owner, qty=1)
    refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})
    why = [e.data["why"] for e in events("tax_free_review").order_by("id")]
    assert why[-1] == "returned"
    after = TaxFreeRecord.objects.get(pk=record.pk)
    assert (after.state, after.form_number) == (record.state, record.form_number)


def test_close_without_money(order, owner, staff):
    ret = received_return(order, owner, qty=3)
    with pytest.raises(PermissionDeniedError):
        close_return(ret.pk, actor=staff, reason="x")
    with pytest.raises(ValidationFailed):
        close_return(ret.pk, actor=owner, reason=" ")
    money = Payment.objects.count(), OrderCredit.objects.count()
    done = close_return(ret.pk, actor=owner, reason="outside the rules")
    assert (done.status, done.decision_reason) == ("closed", "outside the rules")
    assert status_of(order) == "returned"
    assert (Payment.objects.count(), OrderCredit.objects.count()) == money
    close_return(ret.pk, actor=owner, reason="again")
    assert events("return_closed").count() == 1 and ReturnLineCost.objects.count() == 1
    costs = owner_selectors.owner_costs(order.pk)
    assert costs["returns"][0].revenue_reversed == 0
    assert costs["profit_net"] == costs["profit_total"] + D("15.00")
    with pytest.raises(TransitionRefused):
        refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})


# --- PayPal parts ---------------------------------------------------------------------------------
@pytest.fixture
def pp_order(owner, staff, variant):
    return paypal_delivered(owner, staff, variant, qty=3)


def capture(order):
    return rows_of(order, "paypal")[0]


def start_paypal(order, owner, qty=1, **kw):
    ret = received_return(order, owner, qty=qty)
    amount = D("25.00") * qty
    plan = refund(ret, owner, amount, {capture(order).pk: amount}, **kw)
    return ret, plan.paypal_parts[0]


def claim(order, part, **kw):
    values = {"capture_id": part.source_payment_id, "amount": part.amount, **kw}
    with transaction.atomic():
        return returns_refund.claim_paypal_part(lock_order(order.pk), part.pk, **values)


def test_a_paypal_part_waits_for_the_gate(pp_order, owner):
    ret, part = start_paypal(pp_order, owner, note="sorry")
    ret.refresh_from_db()
    assert (ret.status, part.status, part.kind) == ("refunding", "pending", "paypal")
    assert status_of(pp_order) == "delivered" and not ReturnLineCost.objects.exists()
    assert events("return_refund_started").count() == 1 and mails("order_return_refunded") == 0

    settle(part)
    ret.refresh_from_db()
    part.refresh_from_db()
    assert (ret.status, part.status) == ("refunded", "completed")
    assert part.refund_payment.method == "paypal" and part.credit_id
    assert status_of(pp_order) == "partially_returned"
    assert balance(Order.objects.get(pk=pp_order.pk)).balance == 0
    assert mails("order_return_refunded") == 1
    settle_again = ReturnLineCost.objects.count()
    with transaction.atomic():
        returns_refund.settle_paypal_part(
            lock_order(pp_order.pk), part.pk, refund_payment_id=0, credit_id=None
        )
    assert ReturnLineCost.objects.count() == settle_again == 1
    assert events("return_refunded").count() == 1


def test_paypal_room_is_asked_from_payments(pp_order, owner):
    ret = received_return(pp_order, owner, qty=1)
    with pytest.raises(ValidationFailed) as e:
        refund(
            ret,
            owner,
            "25.00",
            {capture(pp_order).pk: D("25.00")},
            paypal_left=lambda row: D("10.00"),
        )
    assert "alloc" in e.value.errors


def test_settle_needs_the_refund_row_of_this_part(pp_order, owner):
    _ret, part = start_paypal(pp_order, owner)
    for bad in (capture(pp_order).pk, 10**9):
        with pytest.raises(PaymentRefused), transaction.atomic():
            returns_refund.settle_paypal_part(
                lock_order(pp_order.pk), part.pk, refund_payment_id=bad, credit_id=None
            )
    part.refresh_from_db()
    assert part.status == "pending"


def test_settle_works_with_the_checks_immediate(pp_order, owner):
    ret, part = start_paypal(pp_order, owner)
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute(
                "SET CONSTRAINTS orders_customerreturn_check, orders_returnline_check, "
                "orders_returnrefund_check, orders_returnline_qty IMMEDIATE"
            )
        locked = lock_order(pp_order.pk)
        row, credit = gate_row(part)
        returns_refund.settle_paypal_part(
            locked, part.pk, refund_payment_id=row.pk, credit_id=credit.pk
        )
    ret.refresh_from_db()
    assert ret.status == "refunded"


def test_claim(pp_order, owner):
    _ret, part = start_paypal(pp_order, owner)
    for kw in ({"amount": D("1.00")}, {"capture_id": 10**9}):
        with pytest.raises(PaymentRefused):
            claim(pp_order, part, **kw)
    assert claim(pp_order, part).status == "pending"
    attempt(part, "unknown")
    with pytest.raises(PaymentInFlight):
        claim(pp_order, part)
    assert fail(part).status == "pending"  # a live attempt: not failed
    with pytest.raises(TransitionRefused):
        drop_paypal_part(part.pk, actor=owner, reason="no")


def test_a_completed_attempt_is_never_sent_twice(pp_order, owner):
    _ret, part = start_paypal(pp_order, owner)
    attempt(part, "completed")
    with pytest.raises(PaymentRefused):
        claim(pp_order, part)
    assert fail(part).status == "pending"


def test_not_sent_then_sent_again(pp_order, owner):
    ret, part = start_paypal(pp_order, owner)
    with transaction.atomic():
        returns_refund.mark_not_sent(lock_order(pp_order.pk), part.pk)
    part.refresh_from_db()
    ret.refresh_from_db()
    assert (part.status, ret.status) == ("failed", "refunding")
    assert claim(pp_order, part).status == "pending"


def test_one_refunding_return_per_order(pp_order, owner):
    start_paypal(pp_order, owner)
    other = received_return(pp_order, owner, qty=1)
    with pytest.raises((TransitionRefused, PaymentInFlight)):
        refund(other, owner, "25.00", {capture(pp_order).pk: D("25.00")})


def test_dropping_the_only_part_closes_the_return(pp_order, owner, staff):
    ret, part = start_paypal(pp_order, owner, qty=3)
    with pytest.raises(StaleOrder):
        drop_paypal_part(part.pk, actor=owner, reason="disputed")
    fail(part)
    with pytest.raises(PermissionDeniedError):
        drop_paypal_part(part.pk, actor=staff, reason="disputed")
    with pytest.raises(ValidationFailed):
        drop_paypal_part(part.pk, actor=owner, reason="")
    drop_paypal_part(part.pk, actor=owner, reason="disputed")
    drop_paypal_part(part.pk, actor=owner, reason="disputed")
    ret.refresh_from_db()
    part.refresh_from_db()
    assert (ret.status, ret.decision_reason) == ("closed", "disputed")
    assert (part.status, part.drop_reason) == ("dropped", "disputed")
    assert status_of(pp_order) == "returned"
    assert events("return_part_dropped").count() == 1 and mails("order_return_refunded") == 0

    # PayPal completes it late: the part is linked, the return and its costs stay
    settle(part)
    ret.refresh_from_db()
    part.refresh_from_db()
    assert (ret.status, part.status) == ("closed", "completed")
    assert events("return_refund_late").count() == 1 and ReturnLineCost.objects.count() == 1
    assert NotificationOutbox.objects.filter(dedupe_key__startswith="return-late:").exists()
    late = owner_selectors.owner_costs(pp_order.pk)["returns"][0]
    assert late.revenue_reversed == D("75.00")


def test_a_mixed_order_is_refunded_when_the_failed_part_is_dropped(owner, staff, variant):
    stock_up(owner, variant, 10)
    order = paypal_delivered(owner, staff, variant, qty=2)
    # move 20.00 of the capture to a cash row: a mixed-method order
    Payment.objects.create(
        order=order,
        kind="reversal",
        method="paypal",
        amount=D("20.00"),
        related_payment=capture(order),
        paypal_event_key=uuid.uuid4().hex,
    )
    Payment.objects.create(order=order, kind="payment", method="cash", amount=D("20.00"))
    ret = received_return(order, owner, qty=2)
    plan = refund(ret, owner, "50.00", {capture(order).pk: D("30.00"), cash(order).pk: D("20.00")})
    part = plan.paypal_parts[0]
    ret.refresh_from_db()
    assert ret.status == "refunding" and ReturnRefund.objects.count() == 2
    fail(part)
    drop_paypal_part(part.pk, actor=owner, reason="refused by PayPal")
    ret.refresh_from_db()
    assert (ret.status, ret.decision_reason) == ("refunded", "")
    assert owner_selectors.owner_costs(order.pk)["returns"][0].revenue_reversed == D("20.00")


def test_a_payment_in_flight_blocks_the_refund(order, owner, monkeypatch):
    ret = received_return(order, owner, qty=1)
    monkeypatch.setattr(hooks, "fire_has_payment_in_flight", lambda o: True)
    with pytest.raises(PaymentInFlight):
        refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})
    assert not ReturnRefund.objects.exists()


# --- review fix round 1 ---------------------------------------------------------------------------
def express_return(owner, staff, variant):
    """2 x 25.00 sent express (with a delivery fee), returned as damaged."""
    stock_up(owner, variant, 10)
    order = confirmed_c_express(owner, staff, variant)
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    lifecycle.ship(order, actor=staff)
    lifecycle.deliver(order, actor=staff)
    order.refresh_from_db()
    return order, received_return(order, owner, qty=2, reason="damaged")


def test_a_lowered_total_is_goods_first_not_shipping(owner, staff, variant):
    order, ret = express_return(owner, staff, variant)
    refund(
        ret,
        owner,
        "50.00",
        {cash(order).pk: D("50.00")},
        shipping=True,
        adjust_reason="no fee",
    )
    ret.refresh_from_db()
    assert ret.shipping_refund == 0
    assert owner_selectors.owner_costs(order.pk)["returns"][0].revenue_reversed == D("50.00")


def test_the_capped_suggestion_needs_no_reason(order, owner):
    row = cash(order)
    first = received_return(order, owner, qty=1)
    refund(first, owner, "70.00", {row.pk: D("70.00")}, adjust_reason="goodwill")
    second = received_return(order, owner, qty=1)  # worth 25.00, only 5.00 still counts as due
    refund(second, owner, "5.00", {row.pk: D("5.00")})
    second.refresh_from_db()
    assert (second.status, second.adjust_reason) == ("refunded", "")


def test_damaged_units_stay_a_loss_in_the_profit(owner, staff, variant):
    order = counter_sale(owner, staff, variant, qty=2)
    ret = received_return(order, owner, qty=2, back=1, damaged=1)
    refund(ret, owner, "50.00", {cash(order).pk: D("50.00")})
    assert ReturnLineCost.objects.get().cost_reversed == D("5.00")  # the sellable unit only
    costs = owner_selectors.owner_costs(order.pk)
    assert costs["profit_net"] == D("-5.00")
    start = timezone.now() - timedelta(days=1)
    assert owner_selectors.profit_between(start, timezone.now() + timedelta(days=1)) == D("-5.00")
    # the Home charts say the same, by day and by channel
    window = {c: Window(start, timezone.now() + timedelta(days=1), c) for c in ("", "store")}
    for w in window.values():
        (point,) = owner_selectors.profit_by_bucket(w, "day").values()
        assert (point.profit, point.revenue) == (D("-5.00"), D("0.00"))
        assert owner_selectors.refunded_for_returns(w) == D("50.00")
    online = Window(start, timezone.now() + timedelta(days=1), "online")
    assert owner_selectors.profit_by_bucket(online, "day") == {}
    assert owner_selectors.refunded_for_returns(online) == 0


def test_a_return_lowers_the_profit_of_the_day_it_finished(order, owner):
    ret = received_return(order, owner, qty=1)
    refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})
    earlier = timezone.now() - timedelta(days=40)
    Order.objects.filter(pk=order.pk).update(delivered_at=earlier)
    window = Window(earlier - timedelta(days=1), timezone.now() + timedelta(days=1))
    points = owner_selectors.profit_by_bucket(window, "day")
    assert [points[d].profit for d in sorted(points)] == [D("60.00"), D("-20.00")]
    assert [points[d].revenue for d in sorted(points)] == [D("75.00"), D("-25.00")]
    assert owner_selectors.profit_between(window.start, window.end) == D("40.00")


def test_the_order_status_is_read_again_before_it_is_moved(order, owner):
    ret = received_return(order, owner, qty=1)
    stale = Order.objects.get(pk=order.pk)  # loaded while the order was still "delivered"
    refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})
    with transaction.atomic():
        lock_order(order.pk)
        returns_refund._order_status(stale)
    assert events("partially_returned").count() == 1
    assert stale.status == "partially_returned"


def test_a_stock_refusal_never_reaches_the_caller_raw(owner, staff, variant, monkeypatch):
    order = delivered_online(owner, staff, variant, qty=1)
    ret = make_return(order, owner)[0]

    def broken(_order):
        raise stock_errors.ValidationFailed()

    monkeypatch.setattr(returns_receive, "stock_for", broken)
    with pytest.raises(TransitionRefused):
        receive(ret, owner)


def test_a_partial_return_renews_the_guest_link_expiry(order, owner):
    Order.objects.filter(pk=order.pk).update(
        access_token_hash="h" * 64, token_expires_at=timezone.now() - timedelta(days=1)
    )
    ret = received_return(order, owner, qty=1)
    refund(ret, owner, "25.00", {cash(order).pk: D("25.00")})
    assert Order.objects.get(pk=order.pk).token_expires_at > timezone.now() + timedelta(days=28)
