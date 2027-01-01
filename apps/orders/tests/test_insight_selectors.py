"""The reads behind the Home charts: they agree with the Home cards and with `profit_between`."""

from datetime import datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.orders import insight_selectors as read
from apps.orders import owner_selectors, portal_selectors
from apps.orders.models import OrderLineCost
from apps.orders.tests.factories import make_line, make_order, make_payment

pytestmark = pytest.mark.django_db
ROME = ZoneInfo("Europe/Rome")


def at(*parts):
    return datetime(*parts, tzinfo=ROME)


def window(first, last, channel=""):
    return read.Window(at(*first), at(*last), channel)


DECEMBER = window((2026, 12, 1), (2027, 1, 1))


def sold(variant, when, *, channel="online", cost="5.00", status="delivered", **kw):
    """One order of 2 x 25.00 delivered at `when`, with its frozen cost."""
    extra = {"delivery_method": None, "payment_option": None} if channel == "store" else {}
    order = make_order(
        status=status, channel=channel, delivered_at=when, created_at=when, **extra, **kw
    )
    line = make_line(order, variant)
    OrderLineCost.objects.create(order_line=line, cost_total=D(cost), profit=D(50) - D(cost))
    return order


def test_sales_fall_on_the_local_day_and_month(variant):
    # 23:30 UTC on 30 November is already 1 December in Rome
    sold(variant, datetime(2026, 11, 30, 23, 30, tzinfo=ZoneInfo("UTC")))
    sold(variant, at(2026, 12, 1, 9), channel="store")
    sold(variant, at(2026, 12, 31, 23, 59))
    sold(variant, at(2027, 1, 1, 0, 0))  # the end is not part of the window
    rows = read.sales(DECEMBER, "day")
    assert {(r.bucket.day, r.channel, r.orders) for r in rows} == {
        (1, "online", 1),
        (1, "store", 1),
        (31, "online", 1),
    }
    assert sum(r.orders for r in read.sales(DECEMBER, "month")) == 3


def test_a_sale_stays_a_sale_when_it_comes_back(variant):
    """The Today card leaves out what came back in full; the charts show it under Returns."""
    today = timezone.localdate()
    now = timezone.localtime().replace(hour=0, minute=1)
    for status in ("delivered", "partially_returned", "returned"):
        sold(variant, now, status=status)
    make_order(status="confirmed")
    start = now.replace(minute=0, second=0, microsecond=0)
    rows = read.sales(read.Window(start, start + timedelta(days=1)), "day")
    card = portal_selectors.home_counts(day=today)
    assert sum(r.orders for r in rows) == 3
    assert card.sales_count == 2
    assert sum(r.amount for r in rows) == card.sales_amount / 2 * 3


def test_products_pieces_and_the_channel(variant, variant2):
    sold(variant, at(2026, 12, 5), coupon_code="X", coupon_discount=D("4.00"))
    sold(variant2, at(2026, 12, 6), channel="store")
    sold(variant2, at(2026, 11, 6), channel="store")
    rows = read.products_sold(DECEMBER)
    assert sum(r["pieces"] for r in rows) == 4 == read.pieces_sold(DECEMBER)
    store = read.products_sold(window((2026, 12, 1), (2027, 1, 1), "store"))
    assert [r["product_id"] for r in store] == [variant2.product_id]
    assert store[0]["revenue"] == D("50.00")


def test_money_received_is_net_and_names_the_person(variant, staff):
    order = sold(variant, at(2026, 12, 5))
    when = {"created_at": at(2026, 12, 5)}
    make_payment(order, amount=D("50.00"), recorded_by=staff, **when)
    make_payment(order, amount=D("20.00"), kind="refund", recorded_by=staff, **when)
    make_payment(order, amount=D("9.00"), created_at=at(2026, 11, 5))
    (row,) = read.money_received(DECEMBER)
    assert (row["method"], row["amount"], row["person_id"]) == ("cash", D("30.00"), staff.pk)
    assert row["person"]


def test_busy_times_and_outcomes(variant):
    for status in ("new", "confirmed", "expired"):
        make_order(status=status, created_at=at(2026, 12, 7, 18, 20))  # a Monday
    assert read.busy_times(DECEMBER) == {(1, 18): 2}
    assert read.placed_by_status(DECEMBER) == {"new": 1, "confirmed": 1, "expired": 1}


def test_dues_add_up_to_the_card():
    now = timezone.now()
    for days in (0, 2, 3, 7, 8, 40):
        make_order(status="confirmed", created_at=now - timedelta(days=days, hours=1))
    paid = make_order(status="confirmed")
    make_payment(paid, amount=paid.total)
    ages = read.dues_by_age(now)
    assert [a.orders for a in ages] == [2, 2, 2]
    card = portal_selectors.home_counts(day=timezone.localdate())
    assert sum(a.amount for a in ages) == card.to_collect_amount


def test_profit_points_add_up_to_profit_between(variant):
    sold(variant, at(2026, 12, 5), cost="5.00")
    sold(variant, at(2026, 12, 5), cost="60.00", channel="store")  # a loss
    sold(variant, at(2026, 12, 9), cost="7.00", status="returned")
    for unit in ("day", "month"):
        points = owner_selectors.profit_by_bucket(DECEMBER, unit).values()
        total = owner_selectors.profit_between(DECEMBER.start, DECEMBER.end)
        assert sum(p.profit for p in points) == total == D("78.00")
        assert sum(p.revenue for p in points) == D("150.00")
    store = owner_selectors.profit_by_bucket(window((2026, 12, 1), (2027, 1, 1), "store"), "month")
    assert [p.profit for p in store.values()] == [D("-10.00")]
    assert owner_selectors.profit_by_product(DECEMBER) == {variant.product_id: D("78.00")}
