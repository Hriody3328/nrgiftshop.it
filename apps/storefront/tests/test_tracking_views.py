# ruff: noqa: F401, F811  (fixtures imported from the orders tests)
"""plan-005 Build B4: tracking by token or grant (T22, T22b, T22c), the resend-link page."""

import sys
import time
from datetime import timedelta
from types import ModuleType

import pytest
from django.test import Client
from django.utils import timezone

from apps.orders.models import Order
from apps.orders.services import access
from apps.orders.tests.svc import make_customer, place
from apps.storefront.tests.test_checkout_views import (
    COST_SENTINEL,
    INLINE_SCRIPT,
    STYLE_ATTR,
    _env,
    category,
    make_product,
    owner,
    shop_ready,
    stocked,
    u,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("shop_ready")]


@pytest.fixture(autouse=True)
def _no_resend_padding(monkeypatch):
    from apps.storefront.views import tracking

    monkeypatch.setattr(tracking, "ORDER_LINK_MIN_SECONDS", 0)


@pytest.fixture
def placed(stocked):
    return place((stocked, 2), option="A", delivery="standard")


@pytest.fixture
def number(placed):
    return placed.order.number


def track(number: str, token: str | None = None) -> str:
    base = u("order", number)
    return f"{base}?t={token}" if token is not None else base


@pytest.fixture
def resend(monkeypatch):
    """Records the calls to `resend.request_link` and still runs the real one."""
    from apps.orders.services import resend as real

    calls: list[tuple[str, str]] = []
    original = real.request_link

    def request_link(number: str, email: str) -> None:
        calls.append((number, email))
        original(number, email)

    monkeypatch.setattr(real, "request_link", request_link)
    return calls


# --- T22 ---------------------------------------------------------------------------------------
def test_no_token_and_no_grant_is_404(client, number):
    assert client.get(track(number)).status_code == 404


def test_a_bad_number_is_404(client, number):
    assert client.get(u("order", "NR-26-1")).status_code == 404
    assert client.get(u("order", "xyz")).status_code == 404


def test_a_good_token_sets_a_grant_and_is_stripped_by_a_redirect(client, placed):
    order = placed.order
    r = client.get(track(order.number, placed.raw_token))
    assert r.status_code == 302 and r["Location"] == track(order.number)
    assert "t=" not in r["Location"] and r["Referrer-Policy"] == "no-referrer"
    page = client.get(r["Location"])
    assert page.status_code == 200
    assert page["Referrer-Policy"] == "same-origin" and page["Cache-Control"] == "no-store"
    assert page["X-Robots-Tag"] == "noindex"
    assert order.number in page.text and "Received" in page.text and "To pay" in page.text
    assert COST_SENTINEL not in page.text
    assert not INLINE_SCRIPT.search(page.text) and not STYLE_ATTR.search(page.text)
    assert "data-pay-slot" in page.text


@pytest.mark.parametrize("kind", ["wrong", "expired", "other_order", "empty"])
def test_bad_tokens_are_404(client, stocked, placed, kind):
    other = place((stocked, 1), session="sess-2", ip="ip-2")
    token = {
        "wrong": "x" * 43,
        "expired": placed.raw_token,
        "other_order": other.raw_token,
        "empty": "",
    }[kind]
    if kind == "expired":
        Order.objects.filter(pk=placed.order.pk).update(
            token_expires_at=timezone.now() - timedelta(minutes=1)
        )
    r = client.get(track(placed.order.number, token))
    assert r.status_code == 404
    assert client.get(track(placed.order.number)).status_code == 404  # no grant was set


def test_token_attempts_are_rate_limited(client, number):
    codes = [client.get(track(number, "bad")).status_code for _ in range(61)]
    assert codes[:60] == [404] * 60 and codes[60] == 429


def test_the_account_that_owns_the_order_needs_no_grant(client, stocked):
    user = make_customer()
    mine = place((stocked, 2), user=user)
    client.force_login(user)
    assert client.get(track(mine.order.number)).status_code == 200
    client.force_login(make_customer())
    assert client.get(track(mine.order.number)).status_code == 404


# --- T22b / T22c -------------------------------------------------------------------------------
def test_t22b_an_old_grant_dies_after_the_link_is_resent(client, placed, resend):
    order = placed.order
    client.get(track(order.number, placed.raw_token))
    assert client.get(track(order.number)).status_code == 200
    r = client.post(u("order_link"), {"number": order.number, "email": order.email})
    assert r.status_code == 303 and resend == [(order.number, order.email)]
    assert client.get(track(order.number)).status_code == 404
    assert client.get(track(order.number, placed.raw_token)).status_code == 404  # old token too


def test_t22c_wrong_email_does_not_rotate_and_answers_the_same(client, placed, resend):
    order = placed.order
    before = Order.objects.get(pk=order.pk).access_token_hash
    wrong = client.post(u("order_link"), {"number": order.number, "email": "other@example.test"})
    assert Order.objects.get(pk=order.pk).access_token_hash == before
    ghost = client.post(
        u("order_link"), {"number": "NR-2026-999999", "email": "other@example.test"}
    )
    right = client.post(u("order_link"), {"number": order.number, "email": order.email})
    assert wrong.status_code == ghost.status_code == right.status_code == 303
    assert wrong["Location"] == ghost["Location"] == right["Location"]
    assert Order.objects.get(pk=order.pk).access_token_hash != before


def test_the_real_resend_module_when_present(client, placed):
    pytest.importorskip("apps.orders.services.resend")
    order = placed.order
    before = Order.objects.get(pk=order.pk).access_token_hash
    wrong = client.post(u("order_link"), {"number": order.number, "email": "other@example.test"})
    assert Order.objects.get(pk=order.pk).access_token_hash == before
    right = client.post(u("order_link"), {"number": order.number, "email": order.email})
    assert wrong.status_code == right.status_code == 303 and wrong["Location"] == right["Location"]
    assert Order.objects.get(pk=order.pk).access_token_hash != before


def test_resend_posts_take_the_same_minimum_time_match_or_not(client, placed, monkeypatch):
    from apps.storefront.views import tracking

    monkeypatch.setattr(tracking, "ORDER_LINK_MIN_SECONDS", 0.2)
    order = placed.order
    took = []
    for email in ("other@example.test", order.email):
        t0 = time.monotonic()
        r = client.post(u("order_link"), {"number": order.number, "email": email})
        took.append(time.monotonic() - t0)
        assert r.status_code == 303
    assert all(t >= 0.2 for t in took)
    assert r["Location"].endswith("?sent=1")


# --- the resend page ---------------------------------------------------------------------------
def test_link_page_form_banner_and_headers(client):
    r = client.get(u("order_link"))
    assert r.status_code == 200 and 'name="number"' in r.text and 'name="email"' in r.text
    assert r["Cache-Control"] == "no-store" and r["X-Robots-Tag"] == "noindex"
    sent = client.get(u("order_link") + "?sent=1")
    assert "we have sent a new link" in sent.text


def test_link_post_with_a_bad_email_is_422(client, resend):
    r = client.post(u("order_link"), {"number": "NR-2026-000001", "email": "nope"})
    assert r.status_code == 422 and resend == []


def test_link_post_is_limited_to_3_per_hour(client, resend):
    data = {"number": "NR-2026-000001", "email": "a@example.test"}
    codes = [client.post(u("order_link"), data).status_code for _ in range(4)]
    assert codes == [303, 303, 303, 429]
    assert Client().post(u("order_link"), data).status_code == 429  # same IP


def test_strangers_cannot_lock_out_the_real_customers_resend(client, placed, resend):
    order = placed.order
    for i in range(4):
        r = Client().post(
            u("order_link"),
            {"number": order.number, "email": "wrong@example.test"},
            REMOTE_ADDR=f"10.9.0.{i}",
        )
        assert r.status_code in (303, 429)
    right = Client().post(
        u("order_link"), {"number": order.number, "email": order.email}, REMOTE_ADDR="10.9.1.1"
    )
    assert right.status_code == 303
