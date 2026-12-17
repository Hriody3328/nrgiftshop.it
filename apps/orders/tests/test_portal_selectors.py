"""T02-T05: the portal read models (order list, Home counts, deliveries, order page, profit)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.orders import owner_selectors
from apps.orders import portal_selectors as ps
from apps.orders.models import Order, OrderCredit, OrderLineCost
from apps.orders.tests.factories import make_line, make_order, make_payment
from apps.orders.tests.svc import confirmed_c, stock_up

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


def _future():
    return timezone.now() + timedelta(hours=5)


def _past():
    return timezone.now() - timedelta(hours=5)


def _paypal(order, amount, **kw):
    return make_payment(
        order,
        method="paypal",
        amount=D(amount),
        paypal_capture_id=f"CAP{order.pk}{kw.pop('n', 1)}",
        verified_at=timezone.now(),
        **kw,
    )


@pytest.fixture
def fleet(db):
    """~15 orders: one per interesting state. Returns name -> Order."""
    o: dict[str, Order] = {}
    o["c_new"] = make_order(
        number="NR-2000-000001", name="Anna Verdi", payment_option="C", expires_at=_future()
    )
    o["c_expired"] = make_order(
        number="NR-2000-000002", name="Old Carla", payment_option="C", expires_at=_past()
    )
    o["b_dep"] = make_order(
        number="NR-2000-000003",
        name="Bruno Deposit",
        payment_option="B",
        deposit_amount=D("20.00"),
        expires_at=_future(),
    )
    _paypal(o["b_dep"], "20.00")
    o["b_wait"] = make_order(
        number="NR-2000-000004",
        name="Bea Waiting",
        payment_option="B",
        deposit_amount=D("20.00"),
        expires_at=_future(),
    )
    o["a_new"] = make_order(
        number="NR-2000-000005", name="Aldo Pays", payment_option="A", expires_at=_future()
    )
    o["conf_cash"] = make_order(
        number="NR-2000-000006",
        name="Gina Cash",
        phone="+39 333 1234567",
        status="confirmed",
        payment_option="C",
        delivery_method="express",
        addr_cap="50100",
        addr_street="Via Zeta 1",
    )
    o["conf_paid"] = make_order(
        number="NR-2000-000007",
        name="Paolo Paid",
        status="confirmed",
        payment_option="C",
        delivery_method="pickup",
    )
    make_payment(o["conf_paid"], amount=o["conf_paid"].total)
    o["shipped"] = make_order(
        number="NR-2000-000008",
        name="Sara Ship",
        status="shipped",
        payment_option="C",
        delivery_method="express",
        addr_cap="50100",
        addr_street="Via Alfa 2",
    )
    o["ready"] = make_order(
        number="NR-2000-000009",
        name="Rita Ready",
        status="ready_for_pickup",
        payment_option="C",
        delivery_method="pickup",
    )
    o["review"] = make_order(
        number="NR-2000-000010", name="Rex Review", status="confirmed", needs_review=True
    )
    o["request"] = make_order(
        number="NR-2000-000011",
        name="Quinn Ask",
        status="confirmed",
        payment_option="C",
        cancel_requested_at=timezone.now(),
    )
    o["request_closed"] = make_order(
        number="NR-2000-000012",
        name="Cleo Closed",
        status="confirmed",
        payment_option="C",
        cancel_requested_at=timezone.now(),
        cancel_request_closed_at=timezone.now(),
        cancel_request_outcome="declined",
    )
    o["delivered"] = make_order(
        number="NR-2000-000013",
        name="Dino Done",
        status="delivered",
        payment_option="C",
        delivered_at=timezone.now(),
    )
    o["store"] = make_order(
        number="NR-2000-000014",
        name="",
        channel="store",
        status="delivered",
        payment_option=None,
        delivery_method=None,
        delivered_at=timezone.now(),
        email=None,
    )
    o["cancelled"] = make_order(number="NR-2000-000015", name="Gone", status="cancelled")
    return o


def _numbers(qs):
    return {x.number for x in qs}


def _n(fleet, *names):
    return {fleet[n].number for n in names}


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"tab": "new"}, ["c_new", "c_expired", "b_dep", "b_wait", "a_new"]),
        (
            {"tab": "confirmed"},
            ["conf_cash", "conf_paid", "review", "request", "request_closed"],
        ),
        ({"tab": "shipped"}, ["shipped", "ready"]),
        ({"filters": ["to_confirm"]}, ["c_new", "b_dep"]),
        ({"filters": ["waiting_payment"]}, ["b_wait", "a_new"]),
        ({"filters": ["ready_pickup"]}, ["ready"]),
        (
            {"filters": ["due"]},
            ["conf_cash", "shipped", "ready", "review", "request", "request_closed"],
        ),
        ({"filters": ["needs_review"]}, ["review"]),
        ({"filters": ["cancel_requested"]}, ["request"]),
        ({"filters": ["due", "cancel_requested"]}, ["request"]),
        ({"method": "express"}, ["conf_cash", "shipped"]),
        ({"channel": "store"}, ["store"]),
        ({"q": "Gina"}, ["conf_cash"]),
        ({"q": "333 1234"}, ["conf_cash"]),
        ({"q": "3331234567"}, ["conf_cash"]),
        ({"q": "000013"}, ["delivered"]),
        ({"q": "nobody-here"}, []),
        ({"filters": ["bogus"], "tab": "bogus"}, None),
    ],
)
def test_t02_order_list_matrix(fleet, kw, expected):
    got = _numbers(ps.order_list(**kw))
    if expected is None:  # unknown keys are ignored: every order
        assert got == {o.number for o in fleet.values()}
    else:
        assert got == _n(fleet, *expected)


def test_t02_list_order_search_email_and_columns(fleet):
    rows = list(ps.order_list())

    assert rows == sorted(rows, key=lambda r: (r.created_at, r.pk), reverse=True)
    paid = next(r for r in rows if r.pk == fleet["conf_paid"].pk)
    assert paid.balance_due == 0 and paid.paid_sum == paid.total
    cash = next(r for r in rows if r.pk == fleet["conf_cash"].pk)
    assert cash.balance_due == cash.total and cash.item_count == 0
    assert _numbers(ps.order_list(q="BUYER@example")) >= {fleet["c_new"].number}


def test_t02_item_count_sums_quantities(variant):
    order = make_order(number="NR-2000-000100")
    make_line(order, variant, qty=2)
    make_line(order, variant, qty=3, position=1)
    (row,) = ps.order_list(q="000100")
    assert row.item_count == 5


@pytest.mark.parametrize("count", [5, 50])
def test_t03_list_query_count_is_constant(django_assert_num_queries, count, variant):
    for i in range(count):
        o = make_order(
            number=f"NR-2000-{200 + i:06d}",
            status="confirmed",
            needs_review=bool(i % 2),
        )
        make_line(o, variant, qty=1)
        make_payment(o, amount=D("1.00"))
    # list() = one query, whatever the rows; filters add no query
    with django_assert_num_queries(1):
        rows = list(ps.order_list(tab="confirmed", filters=["due"], q="NR"))
    assert len(rows) == count
    with django_assert_num_queries(1):
        list(ps.order_list(filters=["needs_review", "to_confirm", "waiting_payment"]))


def test_t04_home_counts(fleet):
    day = timezone.localdate()
    h = ps.home_counts(day=day)
    # C new (c_new) + B with deposit (b_dep); A, waiting B, expired C excluded
    assert h.to_confirm == 2
    assert h.to_prepare == 5  # confirmed: cash, paid, review, request, request_closed
    assert h.deliveries == 2  # express: conf_cash (Confirmed) + shipped
    assert h.cancel_requests == 1
    assert h.needs_review == 1
    assert h.rate_jumps is None
    total_due = sum(
        (
            fleet[k].total
            for k in ("conf_cash", "shipped", "ready", "review", "request", "request_closed")
        ),
        D("0"),
    )
    assert h.to_collect_count == 6
    assert h.to_collect_amount == total_due
    assert h.sales_count == 2  # delivered + the counter sale, both today
    assert h.sales_amount == fleet["delivered"].total + fleet["store"].total
    assert h.low_stock == 0
    assert ps.home_counts(day=day, owner=True).rate_jumps == 0


def test_t04_home_counts_query_count(fleet, django_assert_max_num_queries):
    with django_assert_max_num_queries(8):
        ps.home_counts(day=timezone.localdate(), owner=True)


def test_t04_sales_use_rome_day_boundaries(shop_ready):
    # 22:30 UTC on 10 Dec = 23:30 in Rome (still the 10th); 23:30 UTC = 00:30 on the 11th.
    late = make_order(
        number="NR-2000-000301",
        status="delivered",
        delivered_at=datetime(2026, 12, 10, 22, 30, tzinfo=UTC),
    )
    next_day = make_order(
        number="NR-2000-000302",
        status="delivered",
        delivered_at=datetime(2026, 12, 10, 23, 30, tzinfo=UTC),
    )
    ten = ps.home_counts(day=datetime(2026, 12, 10).date())
    eleven = ps.home_counts(day=datetime(2026, 12, 11).date())
    assert (ten.sales_count, ten.sales_amount) == (1, late.total)
    assert (eleven.sales_count, eleven.sales_amount) == (1, next_day.total)
    assert OrderLineCost.objects.count() == 0


def test_deliveries_sorted_and_with_balance(fleet):
    rows = ps.deliveries()
    assert [r.order.pk for r in rows] == [fleet["shipped"].pk, fleet["conf_cash"].pk]  # Alfa, Zeta
    row = rows[0]
    assert row.bal.balance == row.order.balance_due == row.order.total
    assert row.state(role="staff").balance == row.order.total


def test_deliveries_query_count(fleet, django_assert_max_num_queries):
    with django_assert_max_num_queries(3):  # the orders + one bulk in-flight query
        ps.deliveries()


def test_payable_orders(fleet):
    got = {o.number for o in ps.payable_orders()}
    assert fleet["conf_paid"].number not in got and fleet["c_new"].number not in got
    assert fleet["conf_cash"].number in got
    assert [o.number for o in ps.payable_orders("Gina")] == [fleet["conf_cash"].number]
    assert len(ps.payable_orders(limit=2)) == 2


def test_counter_variants(owner, variant, variant2):
    stock_up(owner, variant, 4)
    from apps.catalogue.models import Variant

    Variant.objects.filter(pk=variant2.pk).update(active=False)
    rows = ps.counter_variants()
    assert [r.variant_id for r in rows] == [variant.pk]
    assert rows[0].available == 4 and rows[0].price == variant.price
    assert ps.counter_variants("rosa")[0].sku == variant.sku
    assert ps.counter_variants("zzz") == []


def test_t05_profit_between_and_costs(owner, staff, variant):
    from apps.orders.pin import pin_for
    from apps.orders.services import ledger, lifecycle

    stock_up(owner, variant, 10, cost="7.77")
    order = confirmed_c(owner, staff, variant)
    ledger.record_staff_payment(order, method="cash", amount=order.total, actor=staff)
    lifecycle.ready(order, actor=staff)
    order.refresh_from_db()
    lifecycle.deliver(order, actor=staff, pin=pin_for(order.pk, order.pin_version))
    order.refresh_from_db()
    start = order.delivered_at - timedelta(minutes=1)
    end = order.delivered_at + timedelta(minutes=1)
    expected = sum(
        (r.profit for r in OrderLineCost.objects.filter(order_line__order=order)), D("0")
    )
    assert expected != 0
    assert owner_selectors.profit_between(start, end) == expected
    assert owner_selectors.profit_between(end, end + timedelta(days=1)) == D("0.00")
    costs = owner_selectors.owner_costs(order.pk)
    assert costs["profit_total"] == expected and costs["shipping_cost_to_shop"] is not None
    assert owner_selectors.owner_order_view(order.pk)[1] == costs


def test_t05_cost_free_modules_import_no_cost_model():
    from apps.orders import actions
    from apps.orders.tests.test_staff_selectors import COST_MODELS, imported_names

    for module in (ps, actions):
        assert not COST_MODELS & imported_names(module)


def test_order_page(owner, staff, fleet, django_assert_max_num_queries):
    order = fleet["request"]
    make_payment(order, amount=D("5.00"), recorded_by=staff)
    OrderCredit.objects.create(order=order, amount=D("1.00"), reason="x", created_by=owner)
    with django_assert_max_num_queries(14):
        page = ps.order_page(order.pk)
    assert page.request_open and not page.in_flight and not page.pin_blocked
    assert page.bal.paid == D("5.00") and page.bal.credits == D("1.00")
    assert page.actors == {staff.pk: staff.email, owner.pk: owner.email}
    assert ps.order_page(999999) is None
    st = page.state(role="staff", viewer=staff)
    assert st.request_open and st.balance == order.total - D("6.00")


def test_order_page_pin_blocked_and_abort_marker(fleet):
    ready = fleet["ready"]
    Order.objects.filter(pk=ready.pk).update(pin_failures=5)
    assert ps.order_page(ready.pk).pin_blocked
