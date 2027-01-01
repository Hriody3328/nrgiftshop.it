"""Order mails and the shop alert (B2): T26, T31, guest cap, Ready PIN, "told" rule, V24, V22."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.db import transaction
from django.utils import timezone

from apps.core.money import format_eur
from apps.notify.models import NotificationOutbox, Status
from apps.notify.rendering import render_email, render_telegram
from apps.notify.services import notify
from apps.orders import emails, pin
from apps.orders.models import OrderLine, OrderLineCost
from apps.orders.services import lifecycle, resend
from apps.orders.services.expiry import expire_due
from apps.orders.services.maintenance import redact_sent_order_links
from apps.orders.tests.svc import (
    confirmed_c,
    confirmed_c_express,
    make_customer,
    paypal_in,
    place,
    stock_up,
)
from apps.shop.models import ShopSettings

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
NOTE = '<a href="https://evil.example/x">click</a>'


@pytest.fixture
def stocked(owner, variant):
    stock_up(owner, variant, 20)
    return variant


def _rows(template: str):
    return list(NotificationOutbox.objects.filter(template=template).order_by("id"))


def test_t26_gift_note_absent_from_placed_escaped_later(owner, staff, stocked):
    buyer = make_customer(verified=True)
    order = place((stocked, 1), option="C", delivery="pickup", user=buyer).order
    OrderLine.objects.filter(order=order).update(gift_note=NOTE)
    emails.order_placed(order, "tok123")
    assert NOTE not in str(_rows("order_placed")[0].context)
    lifecycle.confirm_c(order, actor=staff)
    row = _rows("order_confirmed")[0]
    html = render_email(row.template, row.context, row.language).html
    assert NOTE not in html
    assert "&lt;a href=" in html


def test_t31_language_dedupe_and_rollback(stocked):
    order = place((stocked, 1)).order
    order.language = "en"
    emails.order_placed(order, "tok123")
    emails.order_placed(order, "tok123")
    (row,) = _rows("order_placed")
    assert row.language == "en"
    assert row.to_address == "buyer@example.test"
    assert order.number in row.context["url"]
    assert row.context["url"].endswith("?t=tok123")
    assert "/en/" in row.context["url"]
    assert "tok123" in render_email(row.template, row.context, "en").text

    class Boom(Exception):
        pass

    other = place((stocked, 1), email="two@example.test", session="s2").order
    with pytest.raises(Boom), transaction.atomic():
        emails.order_placed(other, "tok999")
        raise Boom
    assert not NotificationOutbox.objects.filter(to_address="two@example.test").exists()


def test_guest_cap_three_per_day(stocked):
    order = place((stocked, 1)).order
    for i in range(3):
        notify(template="order_placed", to_address="buyer@example.test", dedupe_key=f"x{i}")
    emails.order_placed(order, "tok")
    assert len(_rows("order_placed")) == 3  # the 4th was skipped
    NotificationOutbox.objects.filter(template="order_placed").update(
        created_at=timezone.now() - timedelta(hours=25)
    )
    emails.order_placed(order, "tok")
    assert len(_rows("order_placed")) == 4


def test_account_orders_are_not_capped(stocked):
    buyer = make_customer(verified=True)
    order = place((stocked, 1), option="C", delivery="pickup", user=buyer).order
    for i in range(3):
        notify(template="order_placed", to_address=order.email, dedupe_key=f"x{i}")
    emails.order_placed(order, "tok")
    assert len(_rows("order_placed")) == 4


def test_ready_mail_pin_only_for_pickup(owner, staff, stocked):
    order = confirmed_c(owner, staff, stocked)
    lifecycle.ready(order, actor=staff)
    order.refresh_from_db()
    (row,) = _rows("order_ready")
    assert row.context["pin"] == pin.pin_for(order.pk, order.pin_version)
    assert row.context["pin"] in render_email(row.template, row.context, row.language).text
    assert "url" not in row.context  # no token link in a lifecycle mail

    express = confirmed_c_express(owner, staff, stocked)
    fake = SimpleNamespace(type="ready_for_pickup", pk=1)
    emails.on_event(express, fake)  # type: ignore[arg-type]
    assert _rows("order_ready")[-1].context["pin"] == ""


def test_unpaid_a_order_expiring_tells_nobody(stocked):
    order = place((stocked, 1)).order
    order.refresh_from_db()
    type(order).objects.filter(pk=order.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    expire_due()
    order.refresh_from_db()
    assert order.status == "expired"
    assert not _rows("order_expired")


def test_c_order_expiring_is_told(stocked):
    buyer = make_customer(verified=True)
    order = place((stocked, 1), option="C", delivery="pickup", user=buyer).order
    type(order).objects.filter(pk=order.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
    expire_due()
    assert len(_rows("order_expired")) == 1


def test_auto_confirm_sends_fresh_link_and_alert(owner, staff, stocked):
    placed = place((stocked, 1))
    order = placed.order
    old_hash = order.access_token_hash
    paypal_in(order, order.total)
    order.refresh_from_db()
    assert order.status == "confirmed"
    assert order.access_token_hash != old_hash
    (row,) = _rows("order_confirmed")
    assert "?t=" in row.context["url"]
    alerts = _rows("order_new_alert")
    assert {a.to_user_id for a in alerts} == {owner.pk, staff.pk}


def test_alert_context_has_no_cost(owner, staff, stocked):
    order = place((stocked, 1)).order
    line = OrderLine.objects.get(order=order)
    OrderLineCost.objects.create(
        order_line=line, cost_total=Decimal("777.77"), profit=Decimal("123.45")
    )
    emails.new_order_alert(order)
    rows = _rows("order_new_alert")
    assert len(rows) == 2
    for row in rows:
        assert set(row.context) == {
            "number", "name", "total", "option", "delivery", "items", "url",
            "coupon_code", "coupon_discount",
        }  # fmt: skip
        text = render_telegram(row.template, row.context, row.language)
        assert "777.77" not in text + str(row.context)
        assert order.number in text


def test_request_link_queues_mail_and_is_generic(stocked):
    order = place((stocked, 1)).order
    assert resend.request_link(order.number, "buyer@example.test") is None
    (row,) = _rows("order_link")
    assert row.context["url"].endswith(f"?t={row.context['url'].split('?t=')[1]}")
    assert resend.request_link("NR-2026-999999", "buyer@example.test") is None
    assert resend.request_link(order.number, "other@example.test") is None
    assert len(_rows("order_link")) == 1


def test_redaction_blanks_url_and_pin_after_seven_days(stocked):
    now = timezone.now()
    old = notify(
        template="order_ready",
        to_address="a@example.test",
        context={"url": "u", "pin": "1", "number": "N", "summary": {}, "lines": []},
    )
    fresh = notify(
        template="order_ready", to_address="b@example.test", context={"url": "u", "pin": "1"}
    )
    pending = notify(template="order_ready", to_address="c@example.test", context={"url": "u"})
    other = notify(template="contact_message", to_address="d@example.test", context={"url": "u"})
    NotificationOutbox.objects.filter(pk=old.pk).update(
        status=Status.SENT, sent_at=now - timedelta(days=8), created_at=now - timedelta(days=8)
    )
    NotificationOutbox.objects.filter(pk=fresh.pk).update(
        status=Status.SENT, sent_at=now - timedelta(days=2), created_at=now - timedelta(days=2)
    )
    NotificationOutbox.objects.filter(pk=other.pk).update(
        status=Status.SENT, sent_at=now - timedelta(days=9), created_at=now - timedelta(days=9)
    )
    assert redact_sent_order_links() == "redacted 1"
    for row in (old, fresh, pending, other):
        row.refresh_from_db()
    assert old.context == {"number": "N"}
    assert fresh.context == {"url": "u", "pin": "1"}
    assert pending.context == {"url": "u"}
    assert other.context == {"url": "u"}


def _deposit_order(stocked):
    return place((stocked, 1)).order  # a guest order; the cap logic does not look at the option


def test_deposit_received_rotates_even_over_the_guest_cap(stocked):
    order = _deposit_order(stocked)
    for i in range(3):
        notify(template="order_placed", to_address=order.email, dedupe_key=f"cap{i}")
    old_hash = order.access_token_hash
    event = SimpleNamespace(type="deposit_received", pk=77)
    emails.on_event(order, event)  # type: ignore[arg-type]
    order.refresh_from_db()
    assert order.access_token_hash != old_hash
    row = NotificationOutbox.objects.get(dedupe_key=f"order-{order.pk}-deposit_received-77")
    assert row.template == "order_placed"
    assert "?t=" in row.context["url"]
    assert not _rows("order_new_alert")


def test_deposit_received_normal_path_queues_once(stocked):
    order = _deposit_order(stocked)
    event = SimpleNamespace(type="deposit_received", pk=5)
    emails.on_event(order, event)  # type: ignore[arg-type]
    emails.on_event(order, event)  # type: ignore[arg-type]
    assert (
        NotificationOutbox.objects.filter(dedupe_key=f"order-{order.pk}-deposit_received-5").count()
        == 1
    )
    assert not _rows("order_new_alert")


def test_coupon_fields_are_in_the_base_and_the_alert_context(owner, staff):
    from apps.orders.tests.factories import make_order

    order = make_order(coupon_discount=Decimal("5.00"), coupon_code="TEN")
    assert emails._base_context(order)["coupon_code"] == "TEN"
    assert emails._base_context(order)["coupon_discount"] == "5.00"
    emails.new_order_alert(order)
    for row in _rows("order_new_alert"):
        assert (row.context["coupon_code"], row.context["coupon_discount"]) == ("TEN", "5.00")


# --- the contract on a durable medium (customer check 2027-01-01) ------------------------------
@pytest.mark.parametrize("lang", ["it", "en"])
def test_the_mails_carry_the_whole_contract(stocked, lang):
    ShopSettings.objects.filter(pk=1).update(
        legal_name="NR Srl", vat_number="12345678903", email="shop@example.test"
    )
    order = place((stocked, 2)).order
    order.language = lang
    emails.order_placed(order, "tok123")
    emails.on_event(order, SimpleNamespace(type="auto_confirmed", pk=9, data={}))
    words = (
        ("Subtotale", "Spedizione", "IVA inclusa", "Diritto di recesso", "Condizioni di vendita")
        if lang == "it"
        else ("Subtotal", "Shipping", "VAT included", "Right of withdrawal", "Terms of sale")
    )
    for template in ("order_placed", "order_confirmed"):
        row = _rows(template)[0]
        mail = render_email(row.template, row.context, lang)
        for body in (mail.html, mail.text):
            for word in (*words, format_eur(order.total), order.addr_street, "P.IVA 12345678903"):
                assert word in body, (template, word)
            assert "PayPal" in body and "shop@example.test" in body
            assert "cost" not in body.lower().replace("costa", "")


def test_mail_of_a_pickup_and_of_a_non_returnable_product(stocked):
    type(stocked.product).objects.filter(pk=stocked.product_id).update(returnable=False)
    buyer = make_customer(verified=True)
    order = place((stocked, 1), option="C", delivery="pickup", user=buyer).order
    order.language = "en"
    emails.order_placed(order, "tok123")
    row = _rows("order_placed")[0]
    text = render_email(row.template, row.context, "en").text
    assert f"{format_eur(order.total)} at pickup" in text and "Shipping: Free" in text
    assert "Cannot be returned: " in text and "Right of withdrawal" not in text
    assert row.context["summary"]["address"] == []


def test_mail_never_asks_again_for_money_already_paid(stocked):
    buyer = make_customer(verified=True)
    order = place((stocked, 2), option="C", delivery="pickup", user=buyer).order
    order = paypal_in(order, "10.00")
    order.language = "en"
    text = emails._summary(order)["payment"]
    assert text == f"€10.00 already paid, {format_eur(order.total - 10)} at pickup"


def test_mail_keeps_the_legal_right_apart_from_the_longer_shop_window(stocked):
    order = place((stocked, 1)).order
    assert (emails._summary(order)["withdraw_days"], emails._summary(order)["extra_days"]) == (
        14,
        30,
    )
    ShopSettings.objects.filter(pk=1).update(return_window_days=14)
    assert emails._summary(order)["extra_days"] == 0
