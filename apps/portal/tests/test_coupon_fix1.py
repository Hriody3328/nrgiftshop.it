"""plan-011 fix round 1 on the portal: locked fields after a 409 (9), `?from=` with a non-ASCII
digit (11), no sorry link on an erased order (12), personal codes masked for staff (13) and the
sorry coupon sent once per 10 minutes (15)."""

# ruff: noqa: F403, F405, F811

import pytest
from django.urls import reverse

from apps.marketing.models import Coupon
from apps.marketing.tests.conftest import make_coupon  # noqa: F401  (fixture)
from apps.notify.models import NotificationOutbox
from apps.orders.tests.factories import make_order
from apps.orders.tests.svc import place

from .orders_fixtures import *
from .test_coupon_pages import edit_data, used_coupon
from .test_coupon_sorry import detail_url, order, post_data, sorry_url  # noqa: F401

pytestmark = pytest.mark.django_db
PERSONAL = "NR-ABCDEFGH"
MASKED = "NR-\u2022\u2022\u2022\u2022\u2022\u2022GH"


def url(name: str, **kw) -> str:
    return reverse(f"portal:{name}", kwargs=kw)


# --- 9 -------------------------------------------------------------------------------------------
def test_after_a_locked_409_the_locked_fields_show_the_stored_values(
    owner_client, owner, make_coupon, stocked
):
    c = used_coupon(make_coupon, stocked, owner)
    reauth(owner_client)
    data = edit_data(owner_client, c, value="25", code="OTHER99")
    response = owner_client.post(url("coupon_edit", coupon_id=c.pk), data)
    assert response.status_code == 409
    form = response.context["form"]
    assert form["value"].value() == "10.00" and form["code"].value() == c.code
    html = response.content.decode()
    assert 'value="25"' not in html and "OTHER99" not in html


# --- 11 ------------------------------------------------------------------------------------------
def test_a_non_ascii_digit_in_from_is_not_a_500(owner_client):
    reauth(owner_client)
    assert owner_client.get(url("coupon_new") + "?from=\u00b2").status_code == 200
    assert owner_client.get(url("coupon_new") + "?from=\u0663").status_code == 200


# --- 12 ------------------------------------------------------------------------------------------
def test_no_sorry_link_when_the_order_is_erased(owner_client, order):
    assert sorry_url(order) in owner_client.get(detail_url(order)).content.decode()
    erased = make_order(email="erased-7@erased.invalid", status="delivered")
    assert erased.user_id is None
    assert sorry_url(erased) not in owner_client.get(detail_url(erased)).content.decode()


# --- 13 ------------------------------------------------------------------------------------------
def personal_coupon(make_coupon):
    return make_coupon(
        PERSONAL, name="Gift", personal=True, recipients=("anna@example.test",), max_uses=1
    )


def test_staff_see_a_masked_personal_code_everywhere_in_the_coupon_pages(
    staff_client, owner_client, make_coupon
):
    c = personal_coupon(make_coupon)
    for page in (url("coupons"), url("coupon_detail", coupon_id=c.pk)):
        html = staff_client.get(page).content.decode()
        assert MASKED in html and PERSONAL not in html, page
    detail = staff_client.get(url("coupon_detail", coupon_id=c.pk)).content.decode()
    assert f"<title>{MASKED}" in detail.replace("\n", "").replace("  ", "") or MASKED in detail
    htmx = staff_client.get(url("coupons"), HTTP_HX_REQUEST="true").content.decode()
    assert PERSONAL not in htmx
    owner_list = owner_client.get(url("coupons")).content.decode()
    owner_detail = owner_client.get(url("coupon_detail", coupon_id=c.pk)).content.decode()
    assert PERSONAL in owner_list and PERSONAL in owner_detail and MASKED not in owner_detail


def test_a_public_code_is_never_masked_for_staff(staff_client, make_coupon):
    make_coupon("NATALE10")
    assert "NATALE10" in staff_client.get(url("coupons")).content.decode()


def test_staff_see_a_masked_personal_code_on_an_order(
    staff_client, owner_client, stocked, make_coupon
):
    personal_coupon(make_coupon)
    order = place((stocked, 1), coupon_code=PERSONAL, email="anna@example.test").order
    assert order.coupon_code == PERSONAL
    staff_html = staff_client.get(detail_url(order)).content.decode()
    assert MASKED in staff_html and PERSONAL not in staff_html
    assert PERSONAL in owner_client.get(detail_url(order)).content.decode()
    receipt = staff_client.get(url("order_receipt_doc", number=order.number)).content.decode()
    assert MASKED in receipt and PERSONAL not in receipt


# --- 15 ------------------------------------------------------------------------------------------
def test_a_second_sorry_coupon_within_ten_minutes_is_refused(owner_client, order):
    reauth(owner_client)
    first = owner_client.post(sorry_url(order), post_data(owner_client, order))
    assert first.status_code == 303
    second = owner_client.post(sorry_url(order), post_data(owner_client, order))
    assert second.status_code == 422
    assert "sorry coupon for this order was just sent" in second.content.decode()
    assert Coupon.objects.count() == 1
    assert NotificationOutbox.objects.filter(template="coupon_personal").count() == 1
