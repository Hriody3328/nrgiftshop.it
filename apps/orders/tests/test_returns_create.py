"""plan-012 A3a: creating a return, and the reads of returns."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders import return_selectors
from apps.orders.errors import (
    DuplicateEntry,
    PermissionDeniedError,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import CustomerReturn, Order, OrderEvent, TaxFreeRecord
from apps.orders.services import returns
from apps.orders.services.returns import LineAsk, create_return, reject_return
from apps.shop.models import ShopSettings

from .return_helpers import (
    counter_sale,
    delivered_online,
    line_of,
    make_return,
    not_returnable,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal


@pytest.fixture
def order(owner, staff, variant):
    return delivered_online(owner, staff, variant, qty=3)


def events(order):
    return list(OrderEvent.objects.filter(order=order, type__startswith="return_").order_by("pk"))


def errors_of(exc_info):
    return set(exc_info.value.errors)


def age(order, days):
    Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now() - timedelta(days=days))


def test_staff_return_waits_for_the_owner(order, staff, owner):
    ret, created = make_return(order, staff, qty=2, note="  box   dented ")
    assert created and ret.status == "requested" and ret.origin == "portal"
    assert ret.number.startswith("RES-") and ret.staff_note == "box dented"
    assert ret.approved_at is None and ret.tax_free_warning is False
    line = ret.lines.get()
    assert (line.qty, line.position, line.variant_id) == (2, 0, line_of(order).variant_id)
    (event,) = events(order)
    assert event.type == "return_requested"
    assert event.data == {"return_id": ret.pk, "number": ret.number, "origin": "portal"}
    alert = NotificationOutbox.objects.get(dedupe_key=f"return-new:{ret.pk}-{owner.pk}")
    assert alert.context["title"] == "Return to approve"
    assert "dented" not in str(alert.context)


def test_owner_return_starts_approved_without_an_alert(order, owner):
    ret, _ = make_return(order, owner)
    assert ret.status == "approved" and ret.approved_by_id == owner.pk and ret.approved_at
    assert [e.type for e in events(order)] == ["return_requested", "return_approved"]
    assert not NotificationOutbox.objects.filter(dedupe_key__startswith="return-new").exists()


def test_counter_sale_can_be_returned(owner, staff, variant):
    ret, _ = make_return(counter_sale(owner, staff, variant), staff)
    assert ret.status == "requested"


def test_events_and_log_hold_no_free_text(order, owner, variant):
    not_returnable(variant)
    ret, _ = make_return(order, owner, note="secret note", exception_reason="secret exception")
    blob = str([e.data for e in events(order)]) + str(
        list(ActivityLog.objects.filter(action="order.return_created").values_list("data"))
    )
    assert "secret" not in blob and str(ret.pk) in blob


@pytest.mark.parametrize(
    ("kw", "field"),
    [
        ({"reason": "nope"}, "reason"),
        ({"note": "x" * 501}, "note"),
        ({"exception_reason": "x" * 301}, "exception_reason"),
        ({"lines": []}, "lines"),
        ({"lines": [LineAsk(i, 1) for i in range(51)]}, "lines"),
    ],
)
def test_bad_input(order, staff, kw, field):
    with pytest.raises(ValidationFailed) as e:
        make_return(order, staff, **kw)
    assert field in errors_of(e)
    assert not CustomerReturn.objects.exists()


def test_bad_lines(order, staff):
    pk = line_of(order).pk
    for lines, field in (
        ([LineAsk(pk, 0)], "lines.0.qty"),
        ([LineAsk(pk, 1), LineAsk(pk, 1)], "lines.1.line"),
        ([LineAsk(999999, 1)], "lines.0.line"),
        ([LineAsk(pk, 4)], "lines.0.qty"),
    ):
        with pytest.raises(ValidationFailed) as e:
            make_return(order, staff, lines=lines)
        assert errors_of(e) == {field}


def test_a_previous_return_lowers_the_cap_and_a_rejected_one_frees_it(order, owner, staff):
    first, _ = make_return(order, staff, qty=2)
    assert return_selectors.units_left(order) == {line_of(order).pk: 1}
    with pytest.raises(ValidationFailed) as e:
        make_return(order, staff, qty=2)
    assert errors_of(e) == {"lines.0.qty"}
    reject_return(first.pk, actor=owner, reason="no", expected_status="requested")
    assert return_selectors.units_left(order) == {line_of(order).pk: 3}
    make_return(order, staff, qty=3)
    assert not return_selectors.can_start_return(order)


def test_only_a_delivered_order(owner, staff, variant):
    from .svc import confirmed_c, stock_up

    stock_up(owner, variant, 5)
    open_order = confirmed_c(owner, staff, variant)
    with pytest.raises(TransitionRefused):
        make_return(open_order, owner)
    assert not return_selectors.can_start_return(open_order)


@pytest.mark.parametrize("cause", ["window", "product"])
def test_outside_the_rules_is_for_the_owner_with_a_reason(order, owner, staff, variant, cause):
    if cause == "window":
        age(order, 31)
        order.refresh_from_db()
    else:
        not_returnable(variant)
    with pytest.raises(TransitionRefused, match="Only the owner"):
        make_return(order, staff, exception_reason="please")
    with pytest.raises(ValidationFailed) as e:
        make_return(order, owner)
    assert errors_of(e) == {"exception_reason"}
    ret, _ = make_return(order, owner, exception_reason="good customer")
    assert ret.exception_reason == "good customer"
    assert (ret.outside_window, ret.non_returnable) == (cause == "window", cause == "product")


def test_the_window_follows_the_setting_and_an_unneeded_reason_is_dropped(order, staff):
    age(order, 31)
    ShopSettings.objects.update(return_window_days=40)
    order.refresh_from_db()
    assert return_selectors.window_end(order) == timezone.localdate(order.delivered_at) + timedelta(
        days=40
    )
    ret, _ = make_return(order, staff, exception_reason="not needed")
    assert ret.outside_window is False and ret.exception_reason == ""


def test_replay_returns_the_first_row_and_writes_nothing(order, staff):
    key = uuid.uuid4()
    ret, _ = make_return(order, staff, entry_key=key)
    count = OrderEvent.objects.count()
    again, created = make_return(order, staff, entry_key=key, qty=2)
    assert (again.pk, created) == (ret.pk, False)
    assert CustomerReturn.objects.count() == 1 and OrderEvent.objects.count() == count


def test_a_key_of_another_user_or_order_is_refused(order, owner, staff, variant2):
    key = uuid.uuid4()
    make_return(order, staff, entry_key=key)
    with pytest.raises(DuplicateEntry):
        make_return(order, owner, entry_key=key)
    other = counter_sale(owner, staff, variant2)
    with pytest.raises(DuplicateEntry):
        make_return(other, staff, entry_key=key)


@pytest.mark.parametrize("same_order", [True, False])
def test_a_lost_entry_key_race(order, owner, staff, variant2, monkeypatch, same_order):
    """The first replay look misses (the other request has not committed yet): the savepoint
    insert hits the UNIQUE and the row is read again."""
    key = uuid.uuid4()
    first, _ = make_return(order, staff, entry_key=key)
    target = order if same_order else counter_sale(owner, staff, variant2)
    real = returns._replay
    calls = []

    def blind_once(*args):
        calls.append(1)
        return None if len(calls) == 1 else real(*args)

    monkeypatch.setattr(returns, "_replay", blind_once)
    if same_order:
        again, created = make_return(target, staff, entry_key=key)
        assert (again.pk, created) == (first.pk, False)
    else:
        with pytest.raises(DuplicateEntry):
            make_return(target, staff, entry_key=key)
    assert CustomerReturn.objects.count() == 1


def test_roles_and_own_order(order, customer, staff):
    with pytest.raises(PermissionDeniedError):
        make_return(order, customer)
    User.objects.filter(pk=staff.pk).update(email=order.email)
    with pytest.raises(PermissionDeniedError, match="own order"):
        make_return(order, staff)
    with pytest.raises(TypeError):
        create_return(actor=staff, entry_key="x", order_id=order.pk, lines=[], reason="other")


def test_tax_free_warning(owner, staff, variant):
    sale = counter_sale(owner, staff, variant)
    TaxFreeRecord.objects.create(
        order=sale,
        operator="Global Blue",
        form_number="AB123456",
        reason_choice="other",
        created_by=staff,
    )
    ret, _ = make_return(sale, staff)
    assert ret.tax_free_warning is True
    assert TaxFreeRecord.objects.get().state == "issued"


# --- selectors -----------------------------------------------------------------------------------
def test_return_list_filters_search_and_money(order, owner, staff, django_assert_num_queries):
    requested, _ = make_return(order, staff)
    approved, _ = make_return(order, owner)
    with django_assert_num_queries(2):  # the pager's count and the page
        rows = list(return_selectors.return_list("open", "", 1))
    assert [r["id"] for r in rows] == [approved.pk, requested.pk]
    assert rows[0]["pcs"] == 1 and rows[0]["order_number"] == order.number
    assert "refund_total" not in rows[0]
    owned = return_selectors.return_list("all", owner=True)
    assert all("refund_total" in r for r in owned)
    assert [r["id"] for r in return_selectors.return_list("approve")] == [requested.pk]
    assert [r["id"] for r in return_selectors.return_list("receive")] == [approved.pk]
    assert not list(return_selectors.return_list("done"))
    assert [r["id"] for r in return_selectors.return_list("all", requested.number)] == [
        requested.pk
    ]
    assert len(return_selectors.return_list("all", order.number)) == 2


@pytest.mark.parametrize(("owner_view", "queries"), [(False, 3), (True, 4)])
def test_return_page(order, staff, django_assert_num_queries, owner_view, queries):
    ret, _ = make_return(order, staff, qty=2)
    with django_assert_num_queries(queries):
        page = return_selectors.return_page(ret.number, owner=owner_view)
        assert page.row.order.number == order.number
    assert page.pcs == 2 and [e["type"] for e in page.timeline] == ["return_requested"]
    assert page.lines[0].unit_price == D("25.00") and page.lines[0].ordered == 3
    assert page.parts == ([] if owner_view else None)
    assert return_selectors.return_page("RES-2000-000001", owner=True) is None


def test_order_reads(order, staff, variant):
    ret, _ = make_return(order, staff, qty=1)
    (line,) = return_selectors.returnable_lines(order, now=timezone.now())
    assert (line.left, line.qty, line.returnable, line.sku) == (2, 3, True, variant.sku)
    (summary,) = return_selectors.order_returns(order.pk)
    assert (summary.number, summary.pcs) == (ret.number, 1)
    (seen,) = return_selectors.customer_returns(order.pk)
    assert (seen.refunded, seen.rejected_reason) == (D("0.00"), "")
    assert not return_selectors.is_outside_window(order)
