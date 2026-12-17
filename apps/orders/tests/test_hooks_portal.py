"""plan-008 A1a hooks: ship check, mail extras, `on_event` context, portal URL, queue helper."""

import pytest
from django.test import override_settings

from apps.notify.models import NotificationOutbox
from apps.orders import emails, hooks
from apps.orders.errors import StaleOrder, TransitionRefused
from apps.orders.models import OrderEvent
from apps.orders.selectors import CUSTOMER_EVENTS
from apps.orders.tests.factories import make_order

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _own_hooks():
    saved = hooks.registered_hooks()
    hooks.clear_hooks()
    yield
    hooks.restore_hooks(saved)


def test_ship_check_passes_with_no_handler_and_refuses_through_one():
    order = make_order()
    hooks.fire_ship_check(order)

    def refuse(o):
        raise TransitionRefused("needs tracking")

    hooks.register_ship_check(refuse)
    hooks.register_ship_check(refuse)  # registering twice keeps one
    with pytest.raises(TransitionRefused, match="needs tracking"):
        hooks.fire_ship_check(order)


def test_mail_extras_merge_and_later_handlers_win():
    order = make_order()
    event = OrderEvent(order=order, type="shipped")
    assert hooks.fire_mail_extras(order, event) == {}
    hooks.register_mail_extras(lambda o, e: {"a": "1", "b": "first"})
    hooks.register_mail_extras(lambda o, e: {"b": "second", "c": e.type})
    assert hooks.fire_mail_extras(order, event) == {"a": "1", "b": "second", "c": "shipped"}


def test_on_event_context_gets_the_extras():
    order = make_order(channel="online", payment_option="C", email="x@example.test")
    event = OrderEvent.objects.create(order=order, type="shipped", from_status="confirmed")
    hooks.register_mail_extras(lambda o, e: {"tracking_number": "TRK123"})
    emails.on_event(order, event)
    row = NotificationOutbox.objects.get(template="order_shipped")
    assert row.context["tracking_number"] == "TRK123"
    assert row.context["number"] == order.number


@override_settings(SITE_URL="https://shop.example.test/")
def test_portal_order_url():
    order = make_order()
    assert (
        emails.portal_order_url(order) == f"https://shop.example.test/portal/orders/{order.number}/"
    )


def test_queue_customer_mail_queues_once_per_dedupe_key():
    order = make_order(email="y@example.test")
    for _ in range(2):
        emails.queue_customer_mail(order, "order_tracking", {"number": order.number}, "k-1")
    assert NotificationOutbox.objects.filter(template="order_tracking").count() == 1


def test_queue_customer_mail_skips_an_erased_address():
    order = make_order(email="erased-1@erased.invalid")
    emails.queue_customer_mail(order, "order_tracking", {}, "k-2")
    assert not NotificationOutbox.objects.filter(template="order_tracking").exists()


def test_stale_order_is_a_transition_refusal_with_default_and_custom_text():
    assert issubclass(StaleOrder, TransitionRefused)
    assert str(StaleOrder()) == "The order changed since you opened it."
    assert str(StaleOrder("already done")) == "already done"


def test_customer_sees_the_declined_event():
    assert "cancel_request_declined" in CUSTOMER_EVENTS
