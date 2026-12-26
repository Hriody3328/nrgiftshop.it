"""T60: the owner's Activity log page (owner only, filters, links, paging, query cap)."""

# ruff: noqa: F403

import re

import pytest
from django.utils import translation

from apps.audit.models import ActivityLog
from apps.audit.services import log_activity
from apps.orders.tests.factories import make_order
from apps.stock.models import Supplier

from .stock_fixtures import *

pytestmark = pytest.mark.django_db
URL = "/portal/activity-log/"
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
STYLE_ATTR = re.compile(r"<[a-z][^>]*\sstyle=", re.I)


@pytest.fixture(autouse=True)
def english():
    with translation.override("en"):
        yield


def test_owner_only(client, owner, staff, customer):
    assert client.get(URL).status_code == 302
    client.force_login(customer)
    assert client.get(URL).status_code == 403
    client.force_login(staff)
    assert client.get(URL).status_code == 403
    client.force_login(owner)
    assert client.get(URL).status_code == 200


def test_menu_item_points_here(owner_client):
    assert 'href="/portal/activity-log/"' in owner_client.get("/portal/").content.decode()


def test_empty_state_and_csp_clean(owner_client):
    html = owner_client.get(URL, {"area": "stock"}).content.decode()
    assert "Nothing matches" in html and "Clear filters" in html
    assert not INLINE_SCRIPT.search(html) and not STYLE_ATTR.search(html)


def test_rows_show_who_what_and_links(owner_client, owner, staff, customer):
    order = make_order()
    supplier = Supplier.objects.create(name="Fiorita Srl", created_by=owner)
    log_activity("order.confirmed", actor=staff, object_type="orders.order", object_id=order.pk)
    log_activity("stock.supplier_created", actor=owner, obj=supplier)
    log_activity("customer.signed_up", actor=customer, obj=customer)
    log_activity("user.staff_created", actor=owner, obj=staff)
    log_activity("auth.login_failed", actor=None)
    html = owner_client.get(URL).content.decode()
    assert f'href="/portal/orders/{order.number}/"' in html
    assert ">Fiorita Srl</a>" in html
    assert f'href="/portal/users/{staff.pk}/"' in html
    assert "Sam Staff" in html and "Olga Owner" in html and "System" in html
    assert "Order confirmed" in html or "Confirmed" in html
    # a customer is a number, never an email or a name
    assert f"Customer #{customer.pk}" in html
    assert customer.email not in html


def test_unknown_object_has_label_without_link(owner_client):
    log_activity("order.confirmed", actor=None, object_type="orders.order", object_id=99999)
    html = owner_client.get(URL).content.decode()
    assert "Order #99999" in html
    assert 'href="/portal/orders/NR-' not in html


def test_filters_actor_area_order(owner_client, owner, staff):
    o1, o2 = make_order(), make_order()
    log_activity("order.confirmed", actor=staff, object_type="orders.order", object_id=o1.pk)
    log_activity("order.rejected", actor=owner, object_type="orders.order", object_id=o2.pk)
    log_activity("stock.adjusted", actor=staff, object_type="stock.variant", object_id=3)
    by_actor = owner_client.get(URL, {"actor": staff.pk}).content.decode()
    assert o1.number in by_actor and o2.number not in by_actor and "Variant #3" in by_actor
    by_area = owner_client.get(URL, {"area": "stock"}).content.decode()
    assert "Variant #3" in by_area and o1.number not in by_area
    by_order = owner_client.get(URL, {"order": o2.number.lower()}).content.decode()
    assert o2.number in by_order and o1.number not in by_order and "Variant #3" not in by_order


def test_order_filter_validates(owner_client):
    bad = owner_client.get(URL, {"order": "123; DROP"}).content.decode()
    assert "Enter an order number like" in bad and "Nothing matches" in bad
    missing = owner_client.get(URL, {"order": "NR-2000-999999"}).content.decode()
    assert "No order with this number." in missing


def test_junk_params_are_ignored(owner_client):
    log_activity("auth.login", actor=None)
    r = owner_client.get(URL, {"actor": "x", "area": "bogus", "before": "-1"})
    assert r.status_code == 200 and "Signed in" in r.content.decode()


def test_older_paging_and_filters_kept(owner_client, staff):
    for _ in range(60):
        log_activity("auth.login", actor=staff)
    html = owner_client.get(URL, {"actor": staff.pk}).content.decode()
    nxt = re.search(r'href="([^"]*before=\d+[^"]*)"', html)
    assert nxt and f"actor={staff.pk}" in nxt.group(1)
    assert html.count('class="s-row al-item"') == 50
    page2 = owner_client.get(nxt.group(1).replace("&amp;", "&")).content.decode()
    assert page2.count('class="s-row al-item"') == 10
    assert "Older" not in page2
    ids = list(ActivityLog.objects.order_by("-id").values_list("id", flat=True))
    assert f"before={ids[49]}" in nxt.group(1)


def test_query_count_is_constant(owner_client, owner, staff, django_assert_num_queries):
    def add(n):
        for _ in range(n):
            order = make_order()
            sup = Supplier.objects.create(name=f"S{order.pk}", created_by=owner)
            log_activity(
                "order.confirmed", actor=staff, object_type="orders.order", object_id=order.pk
            )
            log_activity("stock.supplier_created", actor=owner, obj=sup)
            log_activity("user.role_changed", actor=owner, obj=staff)

    add(1)
    small = _count(owner_client)
    add(15)
    with django_assert_num_queries(small):
        owner_client.get(URL)
    # 4 base (session, user, team, log) + 2 labels (orders, suppliers) + the portal's session write
    assert small <= 9


def _count(client) -> int:
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as ctx:
        client.get(URL)
    return len(ctx)


def test_customer_rows_link_to_the_customer_page(owner_client, customer):
    log_activity("customer.signed_up", actor=customer, obj=customer)
    html = owner_client.get(URL).content.decode()
    assert f'href="/portal/customers/{customer.pk}/"' in html


def test_order_filter_includes_payment_and_refund_attempts(owner_client):
    o1, o2 = make_order(), make_order()
    log_activity("order.confirmed", actor=None, object_type="orders.order", object_id=o1.pk)
    log_activity(
        "payments.capture_ok",
        actor=None,
        object_type="payments.paymentattempt",
        object_id=7,
        data={"order_id": o1.pk},
    )
    log_activity(
        "payments.refund_started",
        actor=None,
        object_type="payments.refundattempt",
        object_id=8,
        data={"order_id": o1.pk},
    )
    log_activity(
        "payments.capture_ok",
        actor=None,
        object_type="payments.paymentattempt",
        object_id=9,
        data={"order_id": o2.pk},
    )
    html = owner_client.get(URL, {"order": o1.number}).content.decode()
    assert html.count('class="s-row al-item"') == 3
    assert "Refund started" in html


@pytest.mark.parametrize("param", ["actor", "before"])
def test_non_ascii_digits_do_not_crash(owner_client, param):
    assert owner_client.get(URL, {param: "²"}).status_code == 200
    assert owner_client.get(URL, {param: "٣"}).status_code == 200


def test_non_ascii_digit_object_ids_do_not_crash(owner_client):
    log_activity("order.confirmed", actor=None, object_type="orders.order", object_id="²")
    assert owner_client.get(URL).status_code == 200


def test_response_is_never_cached(owner_client):
    assert "no-store" in owner_client.get(URL)["Cache-Control"]


def test_nul_in_a_search_is_harmless_on_a_stock_list(owner_client):
    assert owner_client.get("/portal/customers/", {"q": "%00"}).status_code == 200
    assert owner_client.get("/portal/suppliers/", {"q": "\x00"}).status_code == 200


def test_marketing_area_chip_and_coupon_labels(owner_client, owner):
    from apps.marketing.models import Coupon

    coupon = Coupon.objects.create(
        code="NATALE10",
        name="x",
        kind="percent",
        value=10,
        starts_at=owner.date_joined,
    )
    log_activity("marketing.coupon.created", actor=owner, obj=coupon)
    log_activity(
        "marketing.coupon.sorry_sent", actor=owner, object_type="orders.order", object_id=1
    )
    html = owner_client.get(URL, {"area": "marketing"}).content.decode()
    assert "Coupon created" in html and "Sorry coupon sent" in html
    assert f'href="/portal/coupons/{coupon.pk}/"' in html and "NATALE10" in html
    assert 'value="marketing"' in owner_client.get(URL).content.decode()
