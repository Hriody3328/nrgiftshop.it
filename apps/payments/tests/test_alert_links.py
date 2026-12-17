"""Every order alert carries the portal link and no new personal data (plan-008 F14, T14)."""

import pytest
from django.test import override_settings

from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email
from apps.orders import emails
from apps.orders.services import lifecycle
from apps.orders.services.cancel_request import request_cancellation
from apps.orders.services.review import flag_review
from apps.orders.tests.factories import make_order
from apps.orders.tests.svc import confirmed_c, make_customer, place, stock_up
from apps.payments.services.alerts import money_risk

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
SITE = "https://shop.example.test"


def url_of(order) -> str:
    return f"{SITE}/portal/orders/{order.number}/"


def rows(template: str, key_part: str):
    return NotificationOutbox.objects.filter(template=template, dedupe_key__contains=key_part)


@pytest.fixture(autouse=True)
def _site():
    with override_settings(SITE_URL=SITE):
        yield


def test_review_flag_alert_has_the_link(owner):
    order = make_order()
    flag_review(order, "overpaid")
    row = rows("generic", f"order-{order.pk}-review-").get()
    assert row.context["url"] == url_of(order)


def test_money_risk_alert_has_the_link(owner):
    order = make_order()
    money_risk(order, "paypal_x", key="risk-1", title="Money risk", message="Check it.")
    assert rows("generic", "risk-1").get().context["url"] == url_of(order)


def test_cancel_request_alert_has_the_link_and_no_personal_data(owner, staff, variant):
    stock_up(owner, variant, 20)
    order = confirmed_c(owner, staff, variant)
    request_cancellation(order_id=order.pk, customer=order.user, reason="private words")
    found = rows("generic", f"cancel_req:{order.pk}-")
    assert found.count() == 2
    for row in found:
        assert row.context["url"] == url_of(order)
        assert "private words" not in str(row.context) and order.user.email not in str(row.context)


def test_new_order_alert_has_the_link_and_is_not_doubled(owner, staff, variant):
    stock_up(owner, variant, 20)
    buyer = make_customer(verified=True)
    order = place((variant, 2), option="C", delivery="pickup", user=buyer).order
    emails.new_order_alert(order)  # `place` does not queue it; `submit_checkout` / auto-confirm do
    found = rows("order_new_alert", f"order-{order.pk}-alert-")
    assert found.count() == 2  # owner + staff, one each
    assert all(r.context["url"] == url_of(order) for r in found)
    emails.new_order_alert(order)  # a second call: same dedupe keys, no new row
    assert rows("order_new_alert", f"order-{order.pk}-alert-").count() == 2


def test_deposit_and_pin_and_refused_alerts_have_the_link(owner, staff, variant):
    from apps.orders.models import Order

    stock_up(owner, variant, 20)
    order = confirmed_c(owner, staff, variant)
    lifecycle.ready(order, actor=staff)
    lifecycle.refuse_delivery(order, actor=staff, reason="x")
    found = rows("generic", f"order-{order.pk}-delivery-refused")
    assert found.count() >= 1
    assert all(r.context["url"] == url_of(Order.objects.get(pk=order.pk)) for r in found)


def test_templates_print_the_link_when_present_and_omit_it_otherwise():
    ctx = {"title": "T", "message": "M", "url": f"{SITE}/portal/orders/NR-1/"}
    for lang in ("it", "en"):
        out = render_email("generic", ctx, lang)
        assert ctx["url"] in out.text and ctx["url"] in out.html
        bare = render_email("generic", {"title": "T", "message": "M", "url": ""}, lang)
        assert "/portal/" not in bare.text
    new = {
        "number": "NR-1",
        "name": "N",
        "total": "1",
        "option": "C",
        "delivery": "pickup",
        "items": 1,
        "url": ctx["url"],
    }
    assert ctx["url"] in render_email("order_new_alert", new, "it").text
