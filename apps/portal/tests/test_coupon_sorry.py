"""The "Send a sorry coupon" action of the owner's order page (plan-011 D8, Q6, K30)."""

# ruff: noqa: F403, F405

import time

import pytest
from django.urls import reverse

from apps.audit.models import ActivityLog
from apps.marketing.models import Coupon, CouponRecipient
from apps.notify.models import NotificationOutbox
from apps.orders.tests.factories import make_order
from apps.orders.tests.svc import place

from .orders_fixtures import *

pytestmark = pytest.mark.django_db


def sorry_url(order) -> str:
    return reverse("portal:coupon_sorry", kwargs={"number": order.number})


def detail_url(order) -> str:
    return reverse("portal:order_detail", kwargs={"number": order.number})


@pytest.fixture
def order(stocked):
    return place((stocked, 1), email="maria@example.test", delivery="pickup").order


def post_data(client, order, **over) -> dict:
    data = {
        "kind": "amount",
        "value": "5",
        "valid_days": "30",
        "issued": client.get(sorry_url(order)).context["issued"],
    }
    data.update(over)
    return data


def test_the_button_shows_for_the_owner_only_and_only_with_a_customer(
    owner_client, staff_client, order, staff
):
    html = owner_client.get(detail_url(order)).content.decode()
    assert sorry_url(order) in html and "Send a sorry coupon" in html
    assert sorry_url(order) not in staff_client.get(detail_url(order)).content.decode()
    counter = make_order(channel="store", email="", status="delivered", delivery_method=None)
    assert sorry_url(counter) not in owner_client.get(detail_url(counter)).content.decode()


def test_access_staff_403_customer_403_anonymous_login_and_unknown_order_404(
    client, owner_client, staff_client, customer_client, order
):
    assert client.get(sorry_url(order)).status_code == 302
    assert customer_client.get(sorry_url(order)).status_code == 403
    assert staff_client.get(sorry_url(order)).status_code == 403
    assert staff_client.post(sorry_url(order), {"kind": "amount", "value": "5"}).status_code == 403
    reauth(owner_client)
    assert owner_client.get("/portal/coupons/sorry/NR-2000-999999/").status_code == 404
    assert not Coupon.objects.exists()


def test_owner_is_sent_to_the_password_first(owner_client, order):
    stale(owner_client)
    response = owner_client.get(sorry_url(order))
    assert response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]


def test_the_page_has_the_defaults_and_no_inline_script_or_style(owner_client, order):
    reauth(owner_client)
    response = owner_client.get(sorry_url(order))
    html = response.content.decode()
    assert response.status_code == 200 and 'value="60"' in html and order.number in html
    assert response["Referrer-Policy"] == "same-origin" and "no-store" in response["Cache-Control"]
    assert "maria@example.test" not in html and "<script" not in html.replace("<script src", "")
    assert " style=" not in html


def test_send_end_to_end_creates_a_personal_coupon_mails_and_logs(owner_client, order):
    reauth(owner_client)
    response = owner_client.post(sorry_url(order), post_data(owner_client, order, valid_days="45"))
    assert response.status_code == 303 and response["Location"] == detail_url(order)
    coupon = Coupon.objects.get()
    assert coupon.code.startswith("NR-") and coupon.personal and coupon.max_uses == 1
    assert str(coupon.value) == "5.00" and coupon.kind == "amount"
    assert CouponRecipient.objects.get(coupon=coupon).email_key == "maria@example.test"
    mail = NotificationOutbox.objects.get(template="coupon_personal")
    assert mail.to_address == "maria@example.test" and coupon.code in str(mail.context)
    log = ActivityLog.objects.get(action="marketing.coupon.sorry_sent")
    assert log.object_type == "orders.order" and log.object_id == str(order.pk)
    assert "example.test" not in str(log.data)
    assert "sorry coupon" in " ".join(follow_messages(owner_client, response)).lower()
    assert "Sorry coupon sent" in owner_client.get(detail_url(order)).content.decode()


def test_percent_and_free_shipping_kinds(owner_client, order, stocked):
    reauth(owner_client)
    other = place((stocked, 1), email="luca@example.test", delivery="pickup").order
    for target, kind, value in ((order, "percent", "15"), (other, "free_shipping", "")):
        r = owner_client.post(
            sorry_url(target), post_data(owner_client, target, kind=kind, value=value)
        )
        assert r.status_code == 303, kind
    assert sorted(Coupon.objects.values_list("kind", flat=True)) == ["free_shipping", "percent"]


def test_bad_input_is_422_with_the_typed_values_and_writes_nothing(owner_client, order):
    reauth(owner_client)
    for over in ({"value": "0"}, {"kind": "bogus"}, {"valid_days": "400"}, {"value": "abc"}):
        r = owner_client.post(sorry_url(order), post_data(owner_client, order, **over))
        assert r.status_code == 422, over
    r = owner_client.post(
        sorry_url(order), post_data(owner_client, order, kind="percent", value="150")
    )
    assert r.status_code == 422 and "between 0.01 and 100" in r.content.decode()
    assert 'value="150"' in r.content.decode()
    assert not Coupon.objects.exists() and not NotificationOutbox.objects.exists()


def test_a_form_without_a_foreign_or_replayed_token_writes_nothing(owner_client, order, stocked):
    reauth(owner_client)
    other = place((stocked, 1), email="luca@example.test", delivery="pickup", ip="ip-2").order
    for token in ("", "junk", owner_client.get(sorry_url(other)).context["issued"]):
        r = owner_client.post(sorry_url(order), post_data(owner_client, order, issued=token))
        assert r.status_code == 422 and "too old" in r.content.decode()
    token = owner_client.get(sorry_url(order)).context["issued"]
    time.sleep(0.05)
    reauth(owner_client)  # a newer password: the earlier form is a replay
    assert (
        owner_client.post(
            sorry_url(order), post_data(owner_client, order, issued=token)
        ).status_code
        == 422
    )
    assert not Coupon.objects.exists()


def test_an_erased_address_is_refused(owner_client):
    gone = make_order(email="erased-9@erased.invalid", status="delivered")
    reauth(owner_client)
    r = owner_client.post(sorry_url(gone), post_data(owner_client, gone))
    assert r.status_code == 422 and "cannot receive a coupon" in r.content.decode()
    assert not Coupon.objects.exists() and not NotificationOutbox.objects.exists()
