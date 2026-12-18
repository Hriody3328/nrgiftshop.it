"""K30 `create_personal_coupon` and D8 `send_sorry_coupon`, with the `coupon_personal` mail."""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.audit.models import ActivityLog
from apps.marketing import errors
from apps.marketing.models import CouponRecipient
from apps.marketing.services import personal
from apps.notify.models import NotificationOutbox
from apps.notify.rendering import render_email, render_telegram
from apps.orders.tests.svc import make_customer, place

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]
D = Decimal
CODE_RE = re.compile(r"^NR-[0-9A-HJKMNP-TV-Z]{8}$")  # Crockford: no I, L, O, U


def test_personal_coupon_shape(owner):
    user = make_customer()
    c = personal.create_personal_coupon(
        actor=owner,
        recipient_user=user,
        kind="percent",
        value=D("15"),
        valid_days=30,
        source="sorry",
    )
    assert CODE_RE.match(c.code)
    assert (c.max_uses, c.max_uses_per_customer, c.personal, c.status) == (1, 1, True, "active")
    assert c.ends_at - c.starts_at == timedelta(days=30)
    row = CouponRecipient.objects.get(coupon=c)
    assert row.user_id == user.pk and row.email_key == user.email
    log = ActivityLog.objects.get(action="marketing.coupon.personal_created")
    assert log.data["source"] == "sorry" and user.email not in str(log.data)


def test_personal_coupon_by_email_only_and_validation(owner):
    c = personal.create_personal_coupon(
        actor=owner, recipient_email="Anna+x@Example.test", kind="free_shipping", valid_days=10,
        source="birthday",
    )  # fmt: skip
    assert CouponRecipient.objects.get(coupon=c).email_key == "anna@example.test"
    assert c.value == 0
    for kw in (
        {"recipient_email": ""},  # no recipient
        {"recipient_email": "a@x.test", "valid_days": 0},
        {"recipient_email": "a@x.test", "valid_days": 366},
        {"recipient_email": "a@x.test", "kind": "percent", "value": D("0")},
        {"recipient_email": "a@x.test", "kind": "amount", "value": D("0")},
        {"recipient_email": "a@x.test", "kind": "bogus"},
    ):
        args = {"actor": owner, "kind": "amount", "value": D("5"), "valid_days": 5, "source": "t"}
        args.update(kw)
        with pytest.raises(errors.ValidationFailed):
            personal.create_personal_coupon(**args)


def test_personal_coupons_get_distinct_codes_and_are_owner_only(owner, staff):
    codes = {
        personal.create_personal_coupon(
            actor=owner,
            recipient_email=f"u{i}@x.test",
            kind="amount",
            value=D("5"),
            valid_days=5,
            source="t",
        ).code
        for i in range(5)
    }
    assert len(codes) == 5
    with pytest.raises(errors.PermissionDeniedError):
        personal.create_personal_coupon(
            actor=staff, recipient_email="a@x.test", kind="amount", value=D("5"), valid_days=5,
            source="t",
        )  # fmt: skip


def test_the_personal_coupon_really_applies_to_its_recipient_only(owner, stocked):
    c = personal.create_personal_coupon(
        actor=owner, recipient_email="anna@x.test", kind="amount", value=D("5"), valid_days=5,
        source="t",
    )  # fmt: skip
    o = place((stocked, 2), coupon_code=c.code, email="anna@x.test").order
    assert o.coupon_discount == D("5.00")


def sorry_order(stocked, **kw):
    user = make_customer()
    kw.setdefault("user", user)
    return place((stocked, 1), email=user.email, **kw).order, user


def test_send_sorry_coupon_creates_the_coupon_queues_the_mail_and_logs(owner, stocked):
    order, user = sorry_order(stocked)
    c = personal.send_sorry_coupon(
        order.pk, actor=owner, kind="percent", value=D("10"), valid_days=60
    )
    assert c.name == f"Sorry {order.number}" and user.email not in c.name
    row = NotificationOutbox.objects.get(template="coupon_personal")
    assert row.to_user_id == user.pk and row.language == order.language
    assert row.dedupe_key == f"coupon-{c.pk}-sent" and row.context["code"] == c.code
    assert user.email not in str(row.context)
    log = ActivityLog.objects.get(action="marketing.coupon.sorry_sent")
    assert (log.object_type, log.object_id) == ("orders.order", str(order.pk))
    assert user.email not in str(log.data)


def test_send_sorry_coupon_for_a_guest_order_mails_the_order_email(owner, stocked):
    order = place((stocked, 1), email="guest@x.test").order
    c = personal.send_sorry_coupon(order.pk, actor=owner, kind="amount", value=D("5"), valid_days=7)
    row = NotificationOutbox.objects.get(template="coupon_personal")
    assert row.to_user_id is None and row.to_address == "guest@x.test"
    assert CouponRecipient.objects.get(coupon=c).email_key == "guest@x.test"


def test_send_sorry_coupon_refuses_an_erased_address_staff_and_unknown_orders(
    owner, staff, stocked
):
    from apps.orders.tests.factories import make_order

    order = place((stocked, 1), email="who@x.test").order
    with pytest.raises(errors.PermissionDeniedError):
        personal.send_sorry_coupon(order.pk, actor=staff, kind="amount", value=D("5"), valid_days=7)
    with pytest.raises(errors.CouponNotFound):
        personal.send_sorry_coupon(999999, actor=owner, kind="amount", value=D("5"), valid_days=7)
    gone = make_order(email="erased-9@erased.invalid", status="delivered")
    with pytest.raises(errors.ValidationFailed):
        personal.send_sorry_coupon(gone.pk, actor=owner, kind="amount", value=D("5"), valid_days=7)
    assert not NotificationOutbox.objects.filter(template="coupon_personal").exists()


def test_a_deactivated_account_falls_back_to_the_order_email(owner, stocked):
    order, user = sorry_order(stocked)
    type(user).objects.filter(pk=user.pk).update(is_active=False)
    personal.send_sorry_coupon(order.pk, actor=owner, kind="amount", value=D("5"), valid_days=7)
    row = NotificationOutbox.objects.get(template="coupon_personal")
    assert row.to_user_id is None and row.to_address == user.email


@pytest.mark.parametrize("lang", ["it", "en"])
@pytest.mark.parametrize("kind", ["percent", "amount", "free_shipping"])
def test_the_coupon_personal_templates_render_in_both_languages_and_channels(
    owner, stocked, lang, kind
):
    order, _ = sorry_order(stocked)
    c = personal.send_sorry_coupon(order.pk, actor=owner, kind=kind, value=D("10"), valid_days=60)
    ctx = NotificationOutbox.objects.get(
        template="coupon_personal", dedupe_key=f"coupon-{c.pk}-sent"
    ).context
    mail = render_email("coupon_personal", ctx, lang)
    assert c.code in mail.subject + mail.text + mail.html
    assert ("Ciao" in mail.text) == (lang == "it")
    assert timezone.localtime(c.ends_at).strftime("%d/%m/%Y") in mail.text
    assert c.code in render_telegram("coupon_personal", ctx, lang)
    if kind == "amount":
        assert "€10.00" in mail.text
    if kind == "percent":
        assert "10%" in mail.text
