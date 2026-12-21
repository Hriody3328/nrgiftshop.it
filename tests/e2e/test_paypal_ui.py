"""PayPal UI states in a real browser (plan-006 WP9): the A done page and the pay page at
360 / 390 / 768 / 1280 px, every answer of our two JSON endpoints, the CSP, and the tracking page
that must never talk to PayPal.

The real PayPal SDK cannot load without keys, and no real PayPal call may ever happen, so:
- the e2e server runs with PayPal "configured" (dummy keys, the FAKE client, see the scratch
  settings `.x/.tmp/e2e_settings.py`); the server never calls PayPal during these tests;
- `https://www.paypal.com/sdk/js` is answered by a small stub (`window.paypal.Buttons`) so our own
  `static/storefront/js/paypal.js` runs for real; every other PayPal host request is aborted and
  counted as a failure;
- `/payments/paypal/attempts/` and `.../capture/` are answered by `page.route` with each documented
  response, so the page shows each state without any money logic running.

The pay section uses `.pay-box`, not `.pp`: `static/storefront/css/style.css` keeps the
design's demo modal rule `.pp { display: none }` (found by this file, fixed 2026-12-16).

Needs the e2e server (port 8001, DB nrgift_e2e_run, settings with the PAYPAL_* dummies above). The
orders are seeded straight into that DB by a subprocess (`SEED`). Run with `-m mobile`:

    PYTHONPATH=".x/.tmp;." E2E_BASE_URL=http://localhost:8001 \
        .venv/Scripts/python -m pytest tests/e2e/test_paypal_ui.py -m mobile -p no:cacheprovider
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, Route, expect
from playwright.sync_api import Error as PlaywrightError
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _watch_console, limits
from test_storefront_ui import HEIGHT, dismiss_cookie_bar, shot

pytestmark = pytest.mark.mobile

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = os.environ.get("E2E_DJANGO_SETTINGS", "e2e_settings")

# Seeds three throwaway orders in the e2e DB and prints one JSON line (run as `python -`).
SEED = r"""
import json
from datetime import timedelta
import django
django.setup()
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override
from apps.core.models import RateBucket
from apps.orders import tokens
from apps.orders.tests.factories import make_order

RateBucket.objects.all().delete()
now = timezone.now()

def mk(**kw):
    raw = tokens.new_raw_token()
    order = make_order(
        access_token_hash=tokens.hash_token(raw), token_expires_at=None,
        email="e2e-paypal@example.it", **kw)
    return order, raw

a, a_raw = mk(payment_option="A", status="new", expires_at=now + timedelta(hours=3))
bal, bal_raw = mk(payment_option="C", status="confirmed", confirmed_at=now,
                  delivery_method="standard", subtotal=50, shipping_fee=0)
qr, _ = mk(payment_option="C", status="shipped", shipped_at=now, subtotal=50, shipping_fee=0)
pay_raw = tokens.new_raw_token()
qr.pay_token_hash = tokens.hash_token(pay_raw)
qr.pay_token_expires_at = now + timedelta(hours=2)
qr.save(update_fields=["pay_token_hash", "pay_token_expires_at"])
col, _ = mk(payment_option="C", status="shipped", shipped_at=now, subtotal=50, shipping_fee=0)
with override("it"):
    out = {
        "a": {"number": a.number,
              "track": reverse("storefront:order", args=[a.number]) + "?t=" + a_raw,
              "done": reverse("storefront:checkout_done", args=[a.number])},
        "balance": {"number": bal.number,
                    "track": reverse("storefront:order", args=[bal.number]) + "?t=" + bal_raw,
                    "pay": reverse("storefront:order_pay", args=[bal.number])},
        "qr": {"number": qr.number,
               "pay": reverse("storefront:order_pay", args=[qr.number]) + "?p=" + pay_raw},
        "collect": {"number": col.number,
                    "url": reverse("portal:payments_collect", args=[col.number])},
    }
print("SEED_JSON " + json.dumps(out))
"""

# The stub SDK. `window.__pp` (set by the test before the click) chooses what the "buyer" does.
STUB_SDK = """
window.paypal = {
  Buttons: function (opts) {
    return {
      render: function (el) {
        var b = document.createElement('button');
        b.type = 'button';
        b.id = 'pp-stub-btn';
        b.textContent = 'PayPal (stub)';
        b.style.minHeight = '48px';
        b.style.minWidth = '160px';
        b.addEventListener('click', function () {
          var plan = window.__pp || { action: 'approve' };
          window.__ppClicks = (window.__ppClicks || 0) + 1;
          Promise.resolve(opts.createOrder()).then(function (id) {
            window.__ppOrderID = id;
            if (plan.action === 'cancel') return opts.onCancel({ orderID: id });
            if (plan.action === 'error') return opts.onError(new Error('stub error'));
            return opts.onApprove({ orderID: id }, {
              restart: function () { window.__ppRestarts = (window.__ppRestarts || 0) + 1; }
            });
          }).catch(function (err) { opts.onError(err); });
        });
        el.appendChild(b);
        return Promise.resolve();
      }
    };
  }
};
"""

# Collects CSP violations (the browser also logs them as console errors) and marks the document.
INIT_JS = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', function (e) {
  window.__csp.push(e.violatedDirective + ' ' + e.blockedURI);
});
"""

PP_HOST = re.compile(r"^https?://([^/]*\.)?(paypal|paypalobjects|paypal-cdn)\.com(/|$)", re.I)
CREATE_URL = re.compile(r".*/payments/paypal/attempts/$")
CAPTURE_URL = re.compile(r".*/payments/paypal/attempts/[^/]+/capture/$")
RELOAD_WAIT_MS = 7000
NO_RELOAD_WAIT_MS = 3500  # the page reloads 2.5 s after a message (RELOAD_MS in paypal.js)

# (name, status, body, message key, reload?, restart?). `None` status = the connection fails.
CREATE_CASES = [
    ("create_409_in_progress", 409, {"code": "payment_in_progress"}, "msg-busy", True),
    ("create_409_expired", 409, {"code": "expired"}, "msg-expired", True),
    ("create_409_not_payable", 409, {"code": "not_payable"}, "msg-closed", True),
    ("create_409_nothing_due", 409, {"code": "nothing_due"}, "msg-closed", True),
    ("create_409_too_many", 409, {"code": "too_many_attempts"}, "msg-limit", True),
    ("create_409_unknown_code", 409, {"code": "review"}, "msg-error", True),
    ("create_429", 429, {}, "msg-limit", False),
    ("create_503", 503, {}, "msg-unavailable", False),
    ("create_500", 500, {}, "msg-error", False),
    ("create_network", None, {}, "msg-network", False),
]
CAPTURE_CASES = [
    ("capture_200_paid", 200, {"result": "paid"}, "msg-paid", True, False),
    ("capture_200_partly", 200, {"result": "partly_paid"}, "msg-partly", True, False),
    ("capture_200_pending", 200, {"result": "pending"}, "msg-pending", True, False),
    ("capture_200_review", 200, {"result": "review"}, "msg-review", True, False),
    ("capture_402_restart", 402, {"restart": True}, "msg-declined", False, True),
    ("capture_402_plain", 402, {}, "msg-declined", False, False),
    (
        "capture_409_restart",
        409,
        {"restart": True, "code": "attempt_closed"},
        "msg-restart",
        False,
        True,
    ),
    ("capture_409_in_progress", 409, {"code": "payment_in_progress"}, "msg-busy", True, False),
    ("capture_409_too_many", 409, {"code": "too_many_attempts"}, "msg-limit", True, False),
    ("capture_409_closed", 409, {"code": "attempt_closed"}, "msg-closed", True, False),
    ("capture_429", 429, {}, "msg-limit", False, False),
    ("capture_503", 503, {}, "msg-unavailable", False, False),
    ("capture_network", None, {}, "msg-network", False, False),
]


@pytest.fixture(scope="module")
def seed() -> dict[str, Any]:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": SETTINGS,
        "PYTHONPATH": os.pathsep.join([str(ROOT / ".x" / ".tmp"), str(ROOT)]),
    }
    run = subprocess.run(
        [sys.executable, "-"],
        input=SEED,
        text=True,
        capture_output=True,
        cwd=ROOT,
        env=env,
        timeout=120,
    )
    lines = [ln for ln in run.stdout.splitlines() if ln.startswith("SEED_JSON ")]
    if run.returncode != 0 or not lines:
        pytest.skip(f"cannot seed the e2e DB with {SETTINGS}: {run.stderr[-400:]}")
    data: dict[str, Any] = json.loads(lines[-1][len("SEED_JSON ") :])
    return data


class Recorder:
    """What one page asked for: our two JSON endpoints and every PayPal host request."""

    def __init__(self) -> None:
        self.creates: list[dict[str, Any]] = []
        self.captures: list[str] = []
        self.csrf_seen: list[str] = []
        self.paypal_requests: list[str] = []
        self.stray_paypal: list[str] = []
        self.console_errors: list[str] = []
        self.create_answer: tuple[int | None, dict[str, Any]] = (
            201,
            {"paypal_order_id": "E2E-PP-1"},
        )
        self.capture_answer: tuple[int | None, dict[str, Any]] = (
            200,
            {"result": "paid", "order_number": "x", "balance_due": "0.00"},
        )


def _answer(route: Route, answer: tuple[int | None, dict[str, Any]]) -> None:
    status, body = answer
    if status is None:
        route.abort("failed")
    else:
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def _wire(page: Page) -> Recorder:
    rec = Recorder()

    def paypal_host(route: Route) -> None:
        url = route.request.url
        rec.paypal_requests.append(url)
        if url.split("?")[0] == "https://www.paypal.com/sdk/js":
            route.fulfill(status=200, content_type="application/javascript", body=STUB_SDK)
        else:
            rec.stray_paypal.append(url)  # nothing but the SDK script may leave for PayPal
            route.abort("blockedbyclient")

    def create(route: Route) -> None:
        req = route.request
        rec.creates.append(json.loads(req.post_data or "{}"))
        rec.csrf_seen.append(req.headers.get("x-csrftoken", ""))
        _answer(route, rec.create_answer)

    def capture(route: Route) -> None:
        rec.captures.append(route.request.url)
        _answer(route, rec.capture_answer)

    page.route(PP_HOST, paypal_host)
    page.route(CREATE_URL, create)
    page.route(CAPTURE_URL, capture)
    page.add_init_script(INIT_JS)
    page.on(
        "console",
        lambda msg: rec.console_errors.append(msg.text) if msg.type == "error" else None,
    )
    page.on("pageerror", lambda exc: rec.console_errors.append(f"pageerror: {exc}"))
    return rec


def _real_errors(rec: Recorder) -> list[str]:
    """Console errors minus the browser's own note for a 4xx / 5xx answer (we send those on
    purpose in the state tests)."""
    return [e for e in rec.console_errors if not e.startswith("Failed to load resource")]


@pytest.fixture(scope="module")
def grants(browser: Browser, e2e_base_url: str, seed: dict[str, Any]) -> dict[str, Any]:
    """One session cookie per guest order (opening the tracking link sets the grant), so each
    test does not use up the per-IP tracking rate limit."""
    states: dict[str, Any] = {}
    for key in ("a", "balance"):
        context = browser.new_context()
        page = context.new_page()
        page.goto(f"{e2e_base_url}{seed[key]['track']}", wait_until="load")
        assert "?t=" not in page.url, "the guest token was not stripped from the URL"
        states[key] = context.storage_state()
        context.close()
    return states


@pytest.fixture
def shopper(browser: Browser, grants: dict[str, Any]) -> Iterator:
    """Factory: a page at `width`, with the grant of `who` ("a" | "balance" | None)."""
    contexts: list[BrowserContext] = []

    def _make(width: int, who: str | None = None) -> tuple[Page, Recorder]:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
            storage_state=grants[who] if who else None,
        )
        contexts.append(context)
        page = context.new_page()
        return page, _wire(page)

    yield _make
    for context in contexts:
        for page in context.pages:
            page.unroute_all(behavior="ignoreErrors")  # no route callback may outlive its test
        context.close()


def _open(page: Page, base: str, path: str) -> Any:
    response = page.goto(f"{base}{path}", wait_until="load")
    dismiss_cookie_bar(page)
    expect(page.locator("#pp-stub-btn")).to_be_visible()  # paypal.js rendered the stub button
    expect(page.locator("[data-pp-status]")).to_have_text("")  # "loading" text is cleared
    page.evaluate("window.__marker = 1")  # survives only while the page is not reloaded
    return response


def _msg(page: Page, key: str) -> str:
    text = page.locator("[data-paypal]").get_attribute(f"data-{key}")
    assert text, f"data-{key} is empty on the page"
    return text


def _click_and_expect(page: Page, text: str) -> None:
    page.locator("#pp-stub-btn").click()
    expect(page.locator("[data-pp-status]")).to_have_text(text)


def _reloaded(page: Page, expected: bool) -> None:
    if expected:
        # polled by hand: wait_for_function evaluates a string, which the page CSP forbids
        for _ in range(RELOAD_WAIT_MS // 250):
            try:
                if page.evaluate("() => window.__marker") != 1:
                    return
            except PlaywrightError:  # the document is being replaced
                return
            page.wait_for_timeout(250)
        pytest.fail("the page did not reload")
    else:
        page.wait_for_timeout(NO_RELOAD_WAIT_MS)
        assert page.evaluate("window.__marker") == 1, "the page reloaded but should not have"


def _csp(page: Page) -> list[str]:
    return page.evaluate("window.__csp || []")


# --- layout, CSP and console at every width --------------------------------------------------
PAGES = ["a_done", "balance_pay", "qr_pay"]


def _page_for(kind: str, seed: dict[str, Any]) -> tuple[str, str | None]:
    """(path, which guest grant to load). The QR page needs no grant: its token makes one."""
    if kind == "a_done":
        return seed["a"]["done"], "a"
    if kind == "balance_pay":
        return seed["balance"]["pay"], "balance"
    return seed["qr"]["pay"], None


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("kind", PAGES)
def test_pay_pages_are_clean(
    shopper, e2e_base_url: str, seed: dict[str, Any], screenshot_dir: Path, kind: str, width: int
):
    path, who = _page_for(kind, seed)
    page, rec = shopper(width, who)
    response = _open(page, e2e_base_url, path)
    problems = page.evaluate(CHECK_JS, limits(width, portal=False))
    problems += _csp(page) + rec.console_errors
    name = f"paypal-{kind}-{width}"
    assert not problems, f"{name} ({shot(page, screenshot_dir, name)}):\n  " + "\n  ".join(problems)
    assert page.locator("main form[action]").count() == 0 or kind == "a_done"
    assert not rec.stray_paypal, f"unexpected PayPal requests: {rec.stray_paypal}"
    assert rec.paypal_requests and all(
        u.startswith("https://www.paypal.com/sdk/js?") for u in rec.paypal_requests
    )
    headers = response.headers
    policy = headers.get("content-security-policy", "")
    assert "https://*.paypal.com" in policy and "https://*.paypalobjects.com" in policy
    assert "frame-ancestors 'none'" in policy and "object-src 'none'" in policy
    assert headers.get("cross-origin-opener-policy") == "same-origin-allow-popups"
    box = page.locator("#pp-stub-btn").bounding_box()
    assert box and box["height"] >= 44 and box["width"] >= 44


def test_sdk_url_carries_only_public_values(shopper, e2e_base_url: str, seed: dict[str, Any]):
    page, rec = shopper(360, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    url = rec.paypal_requests[0]
    assert "client-id=e2e-dummy-client-id" in url and "currency=EUR" in url
    assert "intent=capture" in url and "components=buttons" in url
    assert "e2e-dummy-secret" not in page.content()
    assert "E2EDUMMYWEBHOOK" not in page.content()


# --- the happy path, then every state ---------------------------------------------------------
def test_create_sends_only_the_order_and_purpose_then_captures(
    shopper, e2e_base_url: str, seed: dict[str, Any]
):
    page, rec = shopper(390, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    _click_and_expect(page, _msg(page, "msg-paid"))
    assert rec.creates == [{"order_number": seed["a"]["number"], "purpose": "full"}]
    assert rec.csrf_seen and rec.csrf_seen[0], "the create call carried no CSRF token"
    assert [u.rsplit("/", 3)[-3] for u in rec.captures] == ["E2E-PP-1"]
    assert page.evaluate("window.__ppRestarts || 0") == 0
    expect(page.locator("[data-pp-buttons]")).to_be_hidden()  # no second payment is invited
    _reloaded(page, True)  # the viewer page reloads so the server shows the truth
    assert not _csp(page)
    assert not _real_errors(rec)


@pytest.mark.parametrize("case", CREATE_CASES, ids=[c[0] for c in CREATE_CASES])
def test_create_answers_on_the_done_page(
    shopper, e2e_base_url: str, seed: dict[str, Any], case: tuple[str, int | None, dict, str, bool]
):
    _name, status, body, key, reload = case
    page, rec = shopper(390, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    rec.create_answer = (status, body)
    _click_and_expect(page, _msg(page, key))
    assert rec.captures == [], "the capture endpoint must not be called when create failed"
    assert page.evaluate("window.__ppRestarts || 0") == 0
    _reloaded(page, reload)
    assert not _csp(page)
    assert not _real_errors(rec)


@pytest.mark.parametrize("case", CAPTURE_CASES, ids=[c[0] for c in CAPTURE_CASES])
def test_capture_answers_on_the_done_page(
    shopper,
    e2e_base_url: str,
    seed: dict[str, Any],
    case: tuple[str, int | None, dict, str, bool, bool],
):
    _name, status, body, key, reload, restart = case
    page, rec = shopper(390, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    rec.capture_answer = (status, body)
    _click_and_expect(page, _msg(page, key))
    assert len(rec.captures) == 1
    assert page.evaluate("window.__ppRestarts || 0") == (1 if restart else 0), (
        "actions.restart() must be called exactly for 402 {restart} and 409 {restart}"
    )
    if status == 200:
        expect(page.locator("[data-pp-buttons]")).to_be_hidden()
    _reloaded(page, reload)
    assert not _csp(page)
    assert not _real_errors(rec)


def test_buyer_cancels_and_can_try_again(shopper, e2e_base_url: str, seed: dict[str, Any]):
    page, rec = shopper(360, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    page.evaluate("window.__pp = { action: 'cancel' }")
    _click_and_expect(page, _msg(page, "msg-cancelled"))
    assert rec.captures == []
    expect(page.locator("#pp-stub-btn")).to_be_visible()  # buttons stay: the buyer may retry
    page.evaluate("window.__pp = { action: 'approve' }")
    _click_and_expect(page, _msg(page, "msg-paid"))
    assert len(rec.creates) == 2 and len(rec.captures) == 1


def test_sdk_error_after_the_server_answered_keeps_that_message(
    shopper, e2e_base_url: str, seed: dict[str, Any]
):
    page, rec = shopper(360, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    rec.create_answer = (503, {})
    _click_and_expect(page, _msg(page, "msg-unavailable"))
    # the SDK calls onError after createOrder rejected: the specific text must stay
    expect(page.locator("[data-pp-status]")).to_have_text(_msg(page, "msg-unavailable"))


def test_sdk_error_without_a_server_message_shows_the_generic_text(
    shopper, e2e_base_url: str, seed: dict[str, Any]
):
    page, rec = shopper(360, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    page.evaluate("window.__pp = { action: 'error' }")
    _click_and_expect(page, _msg(page, "msg-error"))
    assert rec.captures == []


def test_status_text_is_an_aria_live_region(shopper, e2e_base_url: str, seed: dict[str, Any]):
    page, _rec = shopper(360, "a")
    _open(page, e2e_base_url, seed["a"]["done"])
    status = page.locator("[data-pp-status]")
    assert status.get_attribute("role") == "status"
    assert status.get_attribute("aria-live") == "polite"


# --- the pay page: viewer reloads, a QR pay grant never does -----------------------------------
def test_pay_page_viewer_reloads_after_payment(shopper, e2e_base_url: str, seed: dict[str, Any]):
    page, rec = shopper(390, "balance")
    _open(page, e2e_base_url, seed["balance"]["pay"])
    expect(page.locator("[data-paypal]")).to_have_attribute("data-purpose", "balance")
    _click_and_expect(page, _msg(page, "msg-paid"))
    assert rec.creates == [{"order_number": seed["balance"]["number"], "purpose": "balance"}]
    _reloaded(page, True)


def test_pay_page_with_a_qr_grant_does_not_reload(shopper, e2e_base_url: str, seed: dict[str, Any]):
    """A pay grant dies with the capture (single use): reloading would only show a 404."""
    page, rec = shopper(390, None)
    _open(page, e2e_base_url, seed["qr"]["pay"])
    assert "?p=" not in page.url, "the pay token was not stripped from the URL"
    expect(page.locator("[data-paypal]")).to_have_attribute("data-purpose", "balance")
    assert page.locator("[data-paypal]").get_attribute("data-reload") in ("", None)
    _click_and_expect(page, _msg(page, "msg-paid"))
    _reloaded(page, False)
    assert rec.creates == [{"order_number": seed["qr"]["number"], "purpose": "balance"}]


def test_pay_page_shows_nothing_personal(shopper, e2e_base_url: str, seed: dict[str, Any]):
    page, _rec = shopper(360, "balance")
    _open(page, e2e_base_url, seed["balance"]["pay"])
    text = page.locator("main").inner_text().lower()
    html = page.content().lower()
    for secret in ("e2e-paypal@example.it", "buyer", "via roma"):
        assert secret not in html
    assert seed["balance"]["number"].lower() in text
    assert "€" in text or "eur" in text


def test_pay_page_without_a_grant_is_404(shopper, e2e_base_url: str, seed: dict[str, Any]):
    page, rec = shopper(360, None)
    response = page.goto(f"{e2e_base_url}{seed['balance']['pay']}", wait_until="load")
    assert response is not None and response.status == 404
    assert rec.paypal_requests == []


# --- the tracking page never talks to PayPal ---------------------------------------------------
@pytest.mark.parametrize("key", ["a", "balance"])
def test_tracking_page_never_requests_paypal(
    shopper, e2e_base_url: str, seed: dict[str, Any], key: str
):
    page, rec = shopper(390, key)
    requests: list[str] = []
    page.on("request", lambda r: requests.append(r.url))
    track = seed[key]["track"].split("?")[0]
    response = page.goto(f"{e2e_base_url}{track}", wait_until="networkidle")
    dismiss_cookie_bar(page)
    assert response is not None and response.status == 200
    assert not [u for u in requests if PP_HOST.match(u)], "the tracking page requested PayPal"
    assert rec.paypal_requests == []
    assert "paypal.com" not in page.content().lower().replace("paypal.com/it", "")
    assert page.locator("script[src*='paypal']").count() == 0
    assert page.locator("[data-paypal]").count() == 0
    policy = response.headers.get("content-security-policy", "")
    assert policy and "paypal" not in policy.lower(), "the tracking CSP must stay strict"
    assert response.headers.get("cross-origin-opener-policy") != "same-origin-allow-popups"
    if key == "balance":  # the pay link is a plain link to the pay page
        link = page.locator(f"a[href='{seed[key]['pay']}']")
        assert link.count() >= 1
        box = link.first.bounding_box()
        assert box and box["height"] >= 44


def test_other_pages_keep_the_strict_csp(shopper, e2e_base_url: str):
    page, rec = shopper(360, None)
    response = page.goto(f"{e2e_base_url}/it/", wait_until="load")
    assert response is not None
    policy = response.headers.get("content-security-policy", "")
    assert policy and "paypal" not in policy.lower()
    assert rec.paypal_requests == []


@pytest.mark.parametrize("width", [360, 1280])
def test_collect_screen_shows_the_qr_and_polls(
    make_page, e2e_base_url: str, seed: dict[str, Any], width: int
):
    """Portal QR collect: "Show QR" is a real form POST, so it must pass Django's CSRF origin
    check in a browser (a `no-referrer` policy makes browsers post `Origin: null` -> 403; found
    by a browser check on 2026-12-16, the Django test client sends no Origin). Then the status
    box polls every 3 s."""
    page = make_page(width)
    errors = _watch_console(page)
    polls: list[int] = []
    page.on(
        "response",
        lambda r: polls.append(r.status) if "/collect/status/" in r.url else None,
    )
    page.goto(f"{e2e_base_url}{seed['collect']['url']}", wait_until="networkidle")
    with page_change(page):
        page.locator(".pm-collect form button[type='submit']").first.click()
    expect(page.locator("#pay-qr svg")).to_be_visible()
    assert "?p=" in page.locator(".pm-link").inner_text()
    page.wait_for_timeout(4500)  # at least one poll (every 3 s)
    assert polls and all(status == 200 for status in polls), polls
    expect(page.locator("#pay-status")).to_be_visible()
    assert page.evaluate(CHECK_JS, limits(width, portal=True)) == []
    assert errors == []
