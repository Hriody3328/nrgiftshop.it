"""T60 (selector half): keyset paging, filters and the query count of `activity_page`."""

import pytest

from apps.audit.selectors import activity_page
from apps.audit.services import log_activity

pytestmark = pytest.mark.django_db


def make_rows(n: int, action: str = "order.confirmed", **kw):
    actor = kw.pop("actor", None)
    return [log_activity(action, actor=actor, **kw) for _ in range(n)]


def test_newest_first_and_next_cursor():
    rows = make_rows(5)
    page = activity_page(limit=3)
    assert [r.pk for r in page.rows] == [rows[4].pk, rows[3].pk, rows[2].pk]
    assert page.next_before_id == rows[2].pk
    older = activity_page(limit=3, before_id=page.next_before_id)
    assert [r.pk for r in older.rows] == [rows[1].pk, rows[0].pk]
    assert older.next_before_id is None


def test_exact_page_has_no_cursor():
    make_rows(3)
    assert activity_page(limit=3).next_before_id is None


def test_paging_is_stable_when_rows_are_added():
    rows = make_rows(4)
    first = activity_page(limit=2)
    make_rows(3)  # new rows arrive while the owner reads
    second = activity_page(limit=2, before_id=first.next_before_id)
    assert [r.pk for r in second.rows] == [rows[1].pk, rows[0].pk]


def test_filters(make_user):
    staff = make_user("s@example.test", "staff")
    mine = log_activity("stock.adjusted", actor=staff, object_type="stock.variant", object_id=7)
    log_activity("order.confirmed", actor=None, object_type="orders.order", object_id=9)
    log_activity("orders_extra.x", actor=None)  # not the "order." area
    assert [r.pk for r in activity_page(actor_id=staff.pk).rows] == [mine.pk]
    assert [r.pk for r in activity_page(area="stock").rows] == [mine.pk]
    assert len(activity_page(area="order").rows) == 1
    assert len(activity_page(object_type="orders.order", object_id=9).rows) == 1
    assert activity_page(object_type="orders.order", object_id=10).rows == []


def test_one_query_whatever_the_size(make_user, django_assert_num_queries):
    staff = make_user("s@example.test", "staff")
    make_rows(6, actor=staff)
    with django_assert_num_queries(1):
        page = activity_page(limit=5)
        assert [r.actor.email for r in page.rows] == ["s@example.test"] * 5
