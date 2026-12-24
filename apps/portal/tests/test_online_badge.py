"""The "new online orders" badge on the Online segment of the orders list: the per-user marker,
the polled fragment, who gets it and that a poll never extends the session."""

# ruff: noqa: F403

from datetime import timedelta
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.sessions.models import Session
from django.utils import timezone

from apps.orders.tests.factories import make_order
from apps.portal.models import OnlineSeenMarker

from .orders_fixtures import *

pytestmark = pytest.mark.django_db
LIST = "/portal/orders/"
BADGE = "/portal/orders/online-badge/"


def poll(client):
    return client.get(BADGE, HTTP_HX_REQUEST="true")


def body(response) -> str:
    return response.content.decode().strip()


def online_order(number: str, **kw):
    return make_order(number=number, **kw)


def store_order(number: str):
    return make_order(
        number=number,
        channel="store",
        status="delivered",
        delivery_method=None,
        payment_option=None,
        shipping_fee=Decimal("0.00"),
    )


def seen_long_ago(user) -> None:
    OnlineSeenMarker.objects.update_or_create(
        user=user, defaults={"online_seen_at": timezone.now() - timedelta(hours=1)}
    )


def test_first_poll_creates_the_marker_and_shows_no_backlog(staff_client, staff):
    online_order("NR-2000-000101")
    response = poll(staff_client)
    assert response.status_code == 200 and body(response) == ""
    assert OnlineSeenMarker.objects.filter(user=staff).count() == 1


def test_counts_online_orders_after_the_marker_only(staff_client, staff):
    online_order("NR-2000-000101", created_at=timezone.now() - timedelta(days=1))
    poll(staff_client)
    store_order("NR-2000-000102")
    assert body(poll(staff_client)) == ""
    online_order("NR-2000-000103")
    html = body(poll(staff_client))
    assert '<b class="o-badge" aria-hidden="true">1</b>' in html
    assert '<span class="sr-only">1 new online order</span>' in html


def test_the_poll_does_not_clear(staff_client, staff):
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    online_order("NR-2000-000102")
    marker = OnlineSeenMarker.objects.get(user=staff).online_seen_at
    for _ in range(2):
        assert "2 new online orders" in body(poll(staff_client))
    assert OnlineSeenMarker.objects.get(user=staff).online_seen_at == marker


def test_opening_online_clears_for_that_user_only(staff_client, staff, staff2_client, staff2):
    seen_long_ago(staff)
    seen_long_ago(staff2)
    online_order("NR-2000-000101")
    response = staff_client.get(LIST + "?ch=online")
    assert response.context["new_online"] == 0
    assert "o-badge" not in response.content.decode()
    assert body(poll(staff_client)) == ""
    assert "1 new online order" in body(poll(staff2_client))


@pytest.mark.parametrize("query", ["", "?ch=store", "?tab=new"])
def test_the_full_page_shows_the_count_and_keeps_it(staff_client, staff, query):
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    response = staff_client.get(LIST + query)
    assert response.context["new_online"] == 1
    html = response.content.decode()
    assert f'hx-get="{BADGE}" hx-trigger="every 60s"' in html
    assert "1 new online order</span>" in html
    assert "1 new online order" in body(poll(staff_client))


def test_a_boosted_tap_on_online_clears_too(staff_client, staff):
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    staff_client.get(LIST + "?ch=online", HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
    assert body(poll(staff_client)) == ""


def test_the_partial_answer_neither_counts_nor_clears(staff_client, staff):
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    for query in ("?q=a", "?ch=online"):
        response = staff_client.get(LIST + query, HTTP_HX_REQUEST="true")
        assert response.context["new_online"] == 0
    assert "1 new online order" in body(poll(staff_client))


def test_over_99(staff_client, staff):
    seen_long_ago(staff)
    for n in range(100):
        online_order(f"NR-2000-{n:06d}")
    html = body(poll(staff_client))
    assert ">99+</b>" in html and "100 new online orders" in html


def test_owner_gets_the_badge(owner_client, owner):
    seen_long_ago(owner)
    online_order("NR-2000-000101")
    response = poll(owner_client)
    assert response.status_code == 200 and "1 new online order" in body(response)
    assert "no-store" in response["Cache-Control"]
    assert "Cookie" in response["Vary"]


@pytest.mark.parametrize("who", ["anonymous", "customer"])
def test_others_get_an_empty_stop_polling_answer(client, customer, who):
    online_order("NR-2000-000101")
    if who == "customer":
        client.force_login(customer)
    response = poll(client)
    # 286: htmx swaps the (empty) body and stops polling; never a redirect to the login page
    assert response.status_code == 286 and response.content == b""
    assert not response.has_header("Location")
    assert not OnlineSeenMarker.objects.exists()


def test_only_get(staff_client):
    assert staff_client.post(BADGE).status_code == 405


def test_poll_query_count(staff_client, staff, django_assert_num_queries):
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    # session, user, marker, one COUNT; no session save
    with django_assert_num_queries(4) as captured:
        poll(staff_client)
    assert captured.captured_queries[-1]["sql"].startswith("SELECT COUNT(*)")


def test_a_poll_does_not_extend_the_session_and_a_page_does(staff_client, staff):
    staff_client.get(LIST)
    key = staff_client.cookies[settings.SESSION_COOKIE_NAME].value
    soon = timezone.now() + timedelta(minutes=5)
    Session.objects.filter(session_key=key).update(expire_date=soon)

    response = poll(staff_client)
    assert response.status_code == 200
    assert settings.SESSION_COOKIE_NAME not in response.cookies
    assert Session.objects.get(session_key=key).expire_date == soon

    response = staff_client.get(LIST)
    assert settings.SESSION_COOKIE_NAME in response.cookies
    assert Session.objects.get(session_key=key).expire_date > soon + timedelta(hours=11)


def test_an_expired_session_gets_the_stop_answer(staff_client, staff):
    staff_client.get(LIST)
    Session.objects.update(expire_date=timezone.now() - timedelta(seconds=1))
    response = poll(staff_client)
    assert response.status_code == 286 and response.content == b""
    assert response.cookies[settings.SESSION_COOKIE_NAME]["max-age"] == 0  # Django's own path


@pytest.mark.parametrize(
    "query", ["?tab=confirmed&ch=online", "?f=due&ch=online", "?q=zzz-nomatch&ch=online"]
)
def test_a_filtered_online_view_keeps_the_badge(staff_client, staff, query):
    """A filter or a tab can hide the new orders, so only the plain Online list clears."""
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    response = staff_client.get(LIST + query)
    assert response.context["new_online"] == 1
    assert "1 new online order" in body(poll(staff_client))


def test_with_new_orders_the_online_link_opens_the_plain_online_list(staff_client, staff):
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    response = staff_client.get(LIST + "?tab=confirmed&q=abc")
    online = next(s for s in response.context["segments"] if s["key"] == "online")
    assert online["url"] == LIST + "?ch=online"
    staff_client.get(online["url"])
    assert body(poll(staff_client)) == ""


def test_without_new_orders_the_online_link_keeps_the_search(staff_client, staff):
    response = staff_client.get(LIST + "?q=abc")
    online = next(s for s in response.context["segments"] if s["key"] == "online")
    assert "q=abc" in online["url"] and "ch=online" in online["url"]


def test_a_history_restore_of_online_clears(staff_client, staff):
    seen_long_ago(staff)
    online_order("NR-2000-000101")
    staff_client.get(
        LIST + "?ch=online", HTTP_HX_REQUEST="true", HTTP_HX_HISTORY_RESTORE_REQUEST="true"
    )
    assert body(poll(staff_client)) == ""


def test_a_marked_request_that_writes_the_session_still_saves_it(rf, staff):
    """`keep_session_expiry` skips only an untouched session: a write is never thrown away."""
    from importlib import import_module

    from django.http import HttpResponse

    from apps.core.middleware import IdleAwareSessionMiddleware

    store = import_module(settings.SESSION_ENGINE).SessionStore()
    store["k"] = "v"
    store.create()
    middleware = IdleAwareSessionMiddleware(lambda request: HttpResponse())
    request = rf.get(BADGE)
    request.COOKIES[settings.SESSION_COOKIE_NAME] = store.session_key
    middleware.process_request(request)
    request.keep_session_expiry = True
    request.session["k"] = "changed"
    response = middleware.process_response(request, HttpResponse())
    assert settings.SESSION_COOKIE_NAME in response.cookies
    assert Session.objects.get(session_key=store.session_key).get_decoded()["k"] == "changed"
