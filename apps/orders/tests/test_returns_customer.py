"""plan-012 slice B: a customer asks for a return of their own delivered online order."""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import ActivityLog
from apps.notify.models import NotificationOutbox
from apps.orders import return_selectors
from apps.orders.errors import (
    DuplicateEntry,
    ReturnNotFound,
    TransitionRefused,
    ValidationFailed,
)
from apps.orders.models import CustomerReturn, Order, OrderEvent, Payment
from apps.orders.services.returns import LineAsk, approve_return, reject_return
from apps.orders.services.returns_customer import request_return
from apps.orders.tests.svc import make_customer
from apps.stock.models import StockMovement

from .return_helpers import counter_sale, delivered_online, line_of, make_return, not_returnable

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture
def mine(owner, staff, variant):
    order = delivered_online(owner, staff, variant, qty=3)
    if order.user_id is None:
        Order.objects.filter(pk=order.pk).update(user=make_customer())
        order.refresh_from_db()
    return order


def ask(order, qty=1, **kw):
    values = {
        "customer": order.user,
        "order_id": order.pk,
        "entry_key": uuid.uuid4(),
        "lines": [LineAsk(line_of(order).pk, qty)],
        "reason": "changed_mind",
    }
    values.update(kw)
    return request_return(**values)


def test_a_request_moves_no_stock_no_money_and_no_status(mine, owner, staff):
    before = (StockMovement.objects.count(), Payment.objects.count(), mine.status)
    ret, created = ask(mine, qty=2, note="the box   was open")
    assert created and (ret.status, ret.origin) == ("requested", "customer")
    assert ret.customer_note == "the box was open" and ret.staff_note == ""
    assert ret.lines.get().qty == 2 and ret.approved_at is None
    mine.refresh_from_db()
    assert (StockMovement.objects.count(), Payment.objects.count(), mine.status) == before
    event = OrderEvent.objects.get(order=mine, type="return_requested")
    log = ActivityLog.objects.get(action="order.return_requested")
    alerts = NotificationOutbox.objects.filter(dedupe_key__startswith=f"return-new:{ret.pk}-")
    assert alerts.count() == User.objects.filter(role__in=["owner", "staff"]).count()
    for text in (event.data, log.data, [a.context for a in alerts]):
        assert "box" not in str(text)  # the free text stays on the row
    mail = NotificationOutbox.objects.get(template="order_return_requested")
    assert mail.to_address == mine.email and mail.context["return_number"] == ret.number


def test_a_note_with_joined_emoji_is_fine(mine):
    ret, _ = ask(mine, note="per mia figlia \U0001f469\u200d\U0001f467")
    assert ret.customer_note == "per mia figlia \U0001f469\U0001f467"


def test_a_return_made_by_the_shop_sends_no_request_mail(mine, staff):
    make_return(mine, staff)
    assert not NotificationOutbox.objects.filter(template="order_return_requested").exists()


def test_the_same_key_gives_the_first_return_back(mine):
    key = uuid.uuid4()
    first, _ = ask(mine, entry_key=key)
    again, created = ask(mine, entry_key=key)
    assert again.pk == first.pk and not created
    assert CustomerReturn.objects.count() == 1


def test_a_foreign_key_reveals_nothing(mine, staff):
    ret, _ = make_return(mine, staff)
    with pytest.raises(DuplicateEntry):
        ask(mine, entry_key=ret.entry_key)


def test_only_one_open_request_then_again_after_a_no(mine, owner):
    ret, _ = ask(mine)
    assert not return_selectors.can_request_return(mine)
    with pytest.raises(TransitionRefused):
        ask(mine)
    reject_return(ret.pk, actor=owner, reason="used", expected_status="requested")
    assert return_selectors.can_request_return(mine)
    again, created = ask(mine, qty=3)
    assert created and again.pk != ret.pk


def test_the_owner_approves_it_like_any_other(mine, owner):
    ret, _ = ask(mine)
    done = approve_return(ret.pk, actor=owner, expected_status="requested")
    assert done.status == "approved"


def test_not_the_customers_order(mine, owner, staff, variant):
    for who in (make_customer(), staff, owner):
        with pytest.raises(ReturnNotFound):
            ask(mine, customer=who)
    with pytest.raises(ReturnNotFound):
        ask(mine, order_id=10**9)
    sale = counter_sale(owner, staff, variant)
    Order.objects.filter(pk=sale.pk).update(user=mine.user)
    sale.refresh_from_db()
    with pytest.raises(ReturnNotFound):  # a counter sale goes back at the counter
        ask(sale)
    assert not return_selectors.can_request_return(sale)
    User.objects.filter(pk=mine.user_id).update(is_active=False)
    with pytest.raises(ReturnNotFound):
        ask(mine)
    assert not CustomerReturn.objects.exists()


def test_outside_the_window(mine):
    old = timezone.now() - timedelta(days=60)
    Order.objects.filter(pk=mine.pk).update(delivered_at=old)
    mine.refresh_from_db()
    assert not return_selectors.can_request_return(mine)
    with pytest.raises(TransitionRefused):
        ask(mine)


def test_a_product_that_cannot_go_back(mine):
    not_returnable(line_of(mine).variant)
    assert not return_selectors.can_request_return(mine)
    with pytest.raises(TransitionRefused):
        ask(mine)


def test_not_more_than_what_is_left(mine, owner):
    make_return(mine, owner, qty=2)
    assert return_selectors.can_request_return(mine)  # one unit left
    with pytest.raises(ValidationFailed) as exc:
        ask(mine, qty=2)
    assert "lines.0.qty" in exc.value.errors
    ask(mine, qty=1)


@pytest.mark.parametrize(
    ("bad", "field"),
    [
        ({"reason": "because"}, "reason"),
        ({"note": "x" * 501}, "note"),
        ({"lines": []}, "lines"),
        ({"lines": [LineAsk(10**9, 1)]}, "lines.0.line"),
    ],
)
def test_bad_input(mine, bad, field):
    with pytest.raises(ValidationFailed) as exc:
        ask(mine, **bad)
    assert field in exc.value.errors
