# ruff: noqa: F401, F811  (fixtures imported from the orders / checkout tests)
"""plan-006 WP6: PayPal buttons on the A/B done page, the pay link on tracking, the pay page, and
the CSP / COOP that go with them (T35, T45, T46 page part, S1, S12, S14, S21, A11, A19)."""

import re
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.orders.models import Order, OrderEvent, Payment
from apps.orders.services import pay_token as pt
from apps.orders.tests.conftest import staff
from apps.orders.tests.svc import place
from apps.payments.models import AttemptStatus, PaymentAttempt
from apps.payments.tests.helpers import (
    FakePayPalClient,
    balance_order,
    new_b,
    script_paid,
    start,
)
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

HOSTS = ("https://*.paypal.com", "https://*.paypalobjects.com")
SDK = "paypal.com/sdk/js"


@pytest.fixture(autouse=True)
def _fake():
    FakePayPalClient.reset()
    yield
    FakePayPalClient.reset()


def _login_with_token(client, placed):
    client.get(u("order", placed.order.number) + f"?t={placed.raw_token}")


@pytest.fixture
def a_placed(stocked):
    return place((stocked, 2), option="A", delivery="standard")


@pytest.fixture
def a_client(client, a_placed):
    _login_with_token(client, a_placed)
    return client


def done(order) -> str:
    return u("checkout_done", order.number)


def pay_url(order, token: str | None = None) -> str:
    base = u("order_pay", order.number)
    return f"{base}?p={token}" if token else base


def policy(response) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for part in response["Content-Security-Policy"].split(";"):
        name, *values = part.split()
        out[name] = values
    return out


def snapshot() -> tuple[int, ...]:
    return (
        Order.objects.count(),
        Payment.objects.count(),
        PaymentAttempt.objects.count(),
        OrderEvent.objects.count(),
    )


def assert_paypal_csp(r) -> None:
    p = policy(r)
    for directive in (
        "script-src",
        "connect-src",
        "frame-src",
        "child-src",
        "img-src",
        "style-src",
    ):
        for host in HOSTS:
            assert host in p[directive], (directive, host)
    assert "data:" in p["img-src"]
    nonces = [v for v in p["script-src"] if v.startswith("'nonce-")]
    assert len(nonces) == 1 and nonces[0] in p["style-src"]
    assert p["frame-ancestors"] == ["'none'"] and p["object-src"] == ["'none'"]
    assert p["base-uri"] == ["'self'"] and p["default-src"] == ["'self'"]
    assert r["Cross-Origin-Opener-Policy"] == "same-origin-allow-popups"
    nonce = nonces[0][len("'nonce-") : -1]
    assert f'nonce="{nonce}"' in r.text and f'data-csp-nonce="{nonce}"' in r.text


def assert_global_csp(r) -> None:
    p = policy(r)
    assert "paypal" not in r["Content-Security-Policy"]
    assert p["script-src"] == ["'self'"] and p["frame-ancestors"] == ["'none'"]
    assert r["Cross-Origin-Opener-Policy"] == "same-origin"


# --- done page: A and B ------------------------------------------------------------------------
def test_a_done_page_shows_buttons_for_full_with_the_csp(a_client, a_placed):
    r = a_client.get(done(a_placed.order))
    assert r.status_code == 200
    assert 'data-purpose="full"' in r.text and f'data-order="{a_placed.order.number}"' in r.text
    assert SDK in r.text and "client-id=test-client-id" in r.text and "currency=EUR" in r.text
    assert "intent=capture" in r.text and "enable-funding=paylater,card" in r.text
    assert "locale=en_GB" in r.text
    assert f"€{a_placed.order.total:,.2f}" in r.text
    assert "paypal.js" in r.text
    assert_paypal_csp(r)
    assert not INLINE_SCRIPT.search(r.text) and not STYLE_ATTR.search(r.text)
    assert r["Cache-Control"] == "no-store" and COST_SENTINEL not in r.text


def test_b_done_page_shows_deposit_and_rest(client, stocked):
    order = new_b(stocked)
    client.force_login(order.user)
    r = client.get(done(order))
    assert 'data-purpose="deposit"' in r.text
    assert f"€{order.deposit_amount:,.2f}" in r.text
    assert f"€{order.total - order.deposit_amount:,.2f}" in r.text
    assert_paypal_csp(r)


def test_italian_page_uses_the_italian_sdk_locale(client, a_placed):
    _login_with_token(client, a_placed)
    r = client.get(u("checkout_done", a_placed.order.number, lang="it"))
    assert "locale=it_IT" in r.text


def test_no_buttons_and_the_old_text_when_not_configured(a_client, a_placed, settings):
    settings.PAYPAL_CLIENT = "integrations.paypal.client.HttpPayPalClient"
    settings.PAYPAL_CLIENT_ID = settings.PAYPAL_CLIENT_SECRET = settings.PAYPAL_MERCHANT_ID = ""
    r = a_client.get(done(a_placed.order))
    assert r.status_code == 200 and SDK not in r.text and "data-paypal" not in r.text
    assert "Payment is not available yet" in r.text
    assert_global_csp(r)


@pytest.mark.parametrize("case", ["flagged", "in_flight", "terminal", "expiring"])
def test_buttons_are_hidden_when_the_order_is_not_payable(a_client, a_placed, case):
    order = a_placed.order
    if case == "flagged":
        Order.objects.filter(pk=order.pk).update(needs_review=True)
    elif case == "in_flight":
        att = start(order, "full")
        PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.CAPTURING)
    elif case == "terminal":
        Order.objects.filter(pk=order.pk).update(status="cancelled")
    else:
        Order.objects.filter(pk=order.pk).update(expires_at=timezone.now() + timedelta(minutes=1))
    r = a_client.get(done(order), follow=False)
    if case == "terminal":  # nothing is reserved any more: on to the order page
        assert r.status_code == 303
        r = a_client.get(r["Location"])
    assert r.status_code == 200 and SDK not in r.text and "data-paypal" not in r.text
    assert_global_csp(r)


def test_after_a_verified_capture_the_done_page_says_received(a_client, a_placed):
    att = start(a_placed.order, "full")
    script_paid(att)
    cap = a_client.post(reverse("payments:capture_attempt", args=[att.paypal_order_id]))
    assert cap.status_code == 200 and cap.json()["result"] == "paid"  # re-issues the grant
    r = a_client.get(done(a_placed.order))
    assert r.status_code == 200 and "Payment received" in r.text and SDK not in r.text
    assert_global_csp(r)


def test_after_a_deposit_the_b_done_page_says_received(client, stocked):
    order = new_b(stocked)
    client.force_login(order.user)
    att = start(order, "deposit")
    script_paid(att)
    cap = client.post(reverse("payments:capture_attempt", args=[att.paypal_order_id]))
    assert cap.status_code == 200
    r = client.get(done(order))
    assert "Payment received" in r.text and SDK not in r.text


def test_in_flight_done_page_says_payment_in_progress(a_client, a_placed):
    att = start(a_placed.order, "full")
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.PENDING)
    assert "Payment in progress" in a_client.get(done(a_placed.order)).text


def test_an_unpaid_order_page_leads_back_to_the_payment(a_client, a_placed):
    """Before: "To pay" with no way to pay once the done page was left (2027-01-01)."""
    order = a_placed.order
    r = a_client.get(u("order", order.number))
    assert f'href="{done(order)}"' in r.text and "Pay now €" in r.text and SDK not in r.text
    assert SDK in a_client.get(done(order)).text
    start(order, "full")
    PaymentAttempt.objects.update(status=AttemptStatus.PENDING)
    assert f'href="{done(order)}"' not in a_client.get(u("order", order.number)).text


def test_c_orders_never_get_buttons(client, stocked):
    from apps.orders.tests.svc import make_customer

    user = make_customer(verified=True)
    placed = place((stocked, 2), option="C", delivery="pickup", user=user)
    client.force_login(user)
    r = client.get(done(placed.order))
    assert SDK not in r.text and r.status_code == 200
    assert_global_csp(r)


# --- tracking: link only, no SDK, global CSP ---------------------------------------------------
@pytest.fixture
def ready(owner, staff, stocked):
    order = balance_order(owner, staff, stocked, ready=True)
    return order


def test_tracking_shows_the_pay_link_while_a_balance_is_due(client, ready):
    client.force_login(ready.user)
    r = client.get(u("order", ready.number))
    assert r.status_code == 200
    assert f'href="{pay_url(ready)}"' in r.text and "Pay the balance €50.00" in r.text
    assert SDK not in r.text and "paypal.js" not in r.text and "data-paypal" not in r.text
    assert_global_csp(r)
    assert "nonce-" not in r["Content-Security-Policy"]


def test_tracking_link_states(client, ready):
    client.force_login(ready.user)
    att = start(ready, "balance")
    assert "Pay the balance" in client.get(u("order", ready.number)).text  # created only
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.CAPTURING)
    r = client.get(u("order", ready.number))
    assert "Payment in progress" in r.text and "Pay the balance" not in r.text
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.CREATED)
    Order.objects.filter(pk=ready.pk).update(needs_review=True)
    assert "Pay the balance" not in client.get(u("order", ready.number)).text


def test_tracking_has_no_link_for_a_new_order_or_when_not_configured(
    client, a_client, a_placed, ready
):
    assert "Pay the balance" not in a_client.get(u("order", a_placed.order.number)).text
    client.force_login(ready.user)
    with override_settings(
        PAYPAL_CLIENT="integrations.paypal.client.HttpPayPalClient",
        PAYPAL_CLIENT_ID="",
        PAYPAL_CLIENT_SECRET="",
        PAYPAL_MERCHANT_ID="",
    ):
        assert "Pay the balance" not in client.get(u("order", ready.number)).text


# --- pay page ----------------------------------------------------------------------------------
def test_pay_page_for_a_viewer_shows_only_number_amount_and_buttons(client, ready):
    client.force_login(ready.user)
    r = client.get(pay_url(ready))
    assert r.status_code == 200
    assert 'data-purpose="balance"' in r.text and ready.number in r.text and "€50.00" in r.text
    assert_paypal_csp(r)
    assert r["Cache-Control"] == "no-store" and r["Referrer-Policy"] == "same-origin"
    assert 'data-reload="1"' in r.text
    for secret in (ready.email, "Pickup code", "Rosa", COST_SENTINEL, "Maria", "Via Roma"):
        assert secret not in r.text
    assert not INLINE_SCRIPT.search(r.text) and not STYLE_ATTR.search(r.text)


def test_pay_token_makes_a_grant_and_strips_the_token(client, ready, staff):
    raw = pt.issue_pay_token(ready, actor=staff)
    before = snapshot()
    r = client.get(pay_url(ready, raw))
    assert r.status_code == 302 and r["Location"] == pay_url(ready)
    assert raw not in r["Location"] and r["Referrer-Policy"] == "no-referrer"
    page = client.get(r["Location"])
    assert page.status_code == 200 and 'data-purpose="balance"' in page.text
    assert 'data-reload=""' in page.text  # a pay grant dies with the capture: no reload
    assert_paypal_csp(page)
    assert page["Referrer-Policy"] == "same-origin"
    for secret in (ready.email, "Pickup code", "Rosa", "Maria"):
        assert secret not in page.text
    assert snapshot() == before


def test_a_pay_grant_never_gives_access_to_tracking(client, ready, staff):
    raw = pt.issue_pay_token(ready, actor=staff)
    client.get(pay_url(ready, raw))
    assert client.get(u("order", ready.number)).status_code == 404
    assert client.get(u("checkout_done", ready.number))["Location"] == u("order", ready.number)


@pytest.mark.parametrize("kind", ["wrong", "expired", "used", "other_order", "empty"])
def test_bad_pay_tokens_are_404(client, ready, staff, owner, stocked, kind):
    other = balance_order(owner, staff, stocked, ready=True)
    raw = pt.issue_pay_token(ready, actor=staff)
    other_raw = pt.issue_pay_token(other, actor=staff)
    token = {"wrong": "x" * 43, "expired": raw, "used": raw, "other_order": other_raw, "empty": ""}[
        kind
    ]
    if kind == "expired":
        Order.objects.filter(pk=ready.pk).update(
            pay_token_expires_at=timezone.now() - timedelta(minutes=1)
        )
    if kind == "used":
        pt.mark_pay_token_used(ready)
    assert client.get(pay_url(ready, token)).status_code == 404
    assert client.get(pay_url(ready)).status_code == 404  # and no grant was set


def test_pay_page_without_token_or_grant_is_404(client, ready):
    assert client.get(pay_url(ready)).status_code == 404
    assert client.get(u("order_pay", "NR-26-1")).status_code == 404
    assert client.get(u("order_pay", "xyz")).status_code == 404


def test_another_customer_cannot_open_the_pay_page(client, ready):
    from apps.orders.tests.svc import make_customer

    client.force_login(make_customer())
    assert client.get(pay_url(ready)).status_code == 404


def test_pay_page_with_nothing_due_shows_no_buttons(client, ready, staff):
    from apps.orders.services import ledger

    ledger.record_staff_payment(ready, method="cash", amount=ready.total, actor=staff)
    client.force_login(ready.user)
    r = client.get(pay_url(ready))
    assert r.status_code == 200 and "Nothing to pay" in r.text and SDK not in r.text
    assert "https://*.paypal.com" in policy(r)["script-src"]  # same policy for every pay-page state


def test_pay_page_in_flight_and_flagged_states(client, ready):
    client.force_login(ready.user)
    att = start(ready, "balance")
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.CAPTURING)
    r = client.get(pay_url(ready))
    assert "being processed" in r.text and SDK not in r.text
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.CREATED)
    Order.objects.filter(pk=ready.pk).update(needs_review=True)
    r = client.get(pay_url(ready))
    assert "not available" in r.text and SDK not in r.text


def test_pay_page_is_rate_limited(client, ready):
    codes = [client.get(pay_url(ready)).status_code for _ in range(61)]
    assert codes[:60] == [404] * 60 and codes[60] == 429


def test_pay_page_per_order_limit_applies_to_clients_with_access_only(client, ready):
    from django.test import Client

    from apps.core import ratelimit
    from apps.storefront.views import pay

    for _ in range(pay.ORDER_LIMIT):
        ratelimit.hit("pay:order", ready.number, limit=pay.ORDER_LIMIT, window_seconds=pay.WINDOW)
    stranger = Client()
    assert stranger.get(pay_url(ready), REMOTE_ADDR="10.9.9.9").status_code == 404
    client.force_login(ready.user)
    assert client.get(pay_url(ready), REMOTE_ADDR="10.9.9.8").status_code == 429


def test_a_strangers_404s_never_fill_the_order_bucket(client, ready, monkeypatch):
    from django.test import Client

    from apps.storefront.views import pay

    monkeypatch.setattr(pay, "ORDER_LIMIT", 2)
    for n in range(6):  # different addresses: only the order bucket could stop them
        assert Client().get(pay_url(ready), REMOTE_ADDR=f"10.8.8.{n}").status_code == 404
    client.force_login(ready.user)
    assert client.get(pay_url(ready), REMOTE_ADDR="10.8.8.99").status_code == 200


def test_a_wrong_token_does_not_fill_the_order_bucket(client, ready, monkeypatch):
    from apps.storefront.views import pay

    monkeypatch.setattr(pay, "ORDER_LIMIT", 2)
    for _ in range(5):
        assert client.get(pay_url(ready, "wrong-token")).status_code == 404
    client.force_login(ready.user)
    assert client.get(pay_url(ready)).status_code == 200


def test_the_pay_page_in_progress_text_makes_no_false_promise(client, ready):
    client.force_login(ready.user)
    att = start(ready, "balance")
    PaymentAttempt.objects.filter(pk=att.pk).update(status=AttemptStatus.CAPTURING)
    r = client.get(pay_url(ready))
    assert "will be updated" not in r.text and "Check again in a few minutes" in r.text


def test_js_restarts_the_sdk_flow_on_a_409_restart():
    js = (Path(settings.BASE_DIR) / "static" / "storefront" / "js" / "paypal.js").read_text("utf-8")
    assert "res.status === 409 && body.restart" in js and "actions.restart()" in js


# --- T35: GET never changes anything -----------------------------------------------------------
def test_t35_gets_with_any_params_change_nothing(client, a_client, a_placed, ready, staff):
    client.force_login(ready.user)
    before = snapshot()
    junk = "?amount=1&status=paid&capture_id=X&paypal_order_id=Y&token=Z&p=bad&PayerID=9"
    a_client.get(done(a_placed.order) + junk)
    client.get(u("order", ready.number) + junk)
    client.get(pay_url(ready) + junk)
    client.get(pay_url(ready) + junk.replace("p=bad", "x=1"))
    assert snapshot() == before
    assert Order.objects.get(pk=ready.pk).status == ready.status


# --- T45: CSP and COOP only where the SDK runs -------------------------------------------------
def test_t45_other_pages_keep_the_global_csp_and_coop(client, a_client, a_placed, ready):
    client.force_login(ready.user)
    for url in (u("order", ready.number), u("home"), u("shop"), u("contact"), u("cart")):
        r = client.get(url)
        assert_global_csp(r)
    assert_global_csp(a_client.get(u("order", a_placed.order.number)))


def test_t45_the_override_is_built_from_secure_csp():
    from apps.payments.csp import paypal_csp

    built = paypal_csp()
    for name in ("frame-ancestors", "object-src", "base-uri", "default-src", "font-src"):
        assert built[name] == settings.SECURE_CSP[name]
    assert "https://*.paypal.com" not in settings.SECURE_CSP["script-src"]  # global untouched


# --- S14: the SDK never captures ---------------------------------------------------------------
def test_static_js_never_asks_the_sdk_to_capture():
    root = Path(settings.BASE_DIR) / "static"
    hits = [
        str(p)
        for p in root.rglob("*")
        if p.suffix in (".js", ".html")
        and "actions.order.capture(" in p.read_text("utf-8", "ignore")
    ]
    assert hits == []
    js = (root / "storefront" / "js" / "paypal.js").read_text("utf-8")
    assert re.search(r"\.order\.(capture|authorize)\(", js) is None
