"""plan-024: PayPal QR at the counter in a real browser (ui-verifier list U1-U13), with the till and
the customer's phone as two browser contexts.

No real PayPal call can happen: the e2e server has PayPal "configured" with the FAKE client, the
phone's SDK is the stub of test_paypal_ui.py, and its create / capture calls are answered by
`page.route`. On the capture answer the database is paid through the real services and gate
(`ops_seed.paypal_capture`), so the till learns it the same way as in production. U11 (PayPal not
configured) needs a server without PayPal: it is covered by the unit tests.

Needs the e2e server (port 8001, DB nrgift_e2e_run), as test_paypal_ui.py. Run with `-m mobile`.
"""

import json
import re
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import pytest
from ops_seed import (
    STAFF_PASSWORD,
    counter_sale_facts,
    expire_counter_sale,
    paypal_capture,
    paypal_deny,
    seed_counter_product,
    seed_desk,
)
from playwright.sync_api import Browser, BrowserContext, Page, Route, expect
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _login_as_owner, _watch_console, limits
from test_paypal_ui import CAPTURE_URL, CREATE_URL, PP_HOST, STUB_SDK
from test_spa_nav import click_menu
from test_storefront_ui import HEIGHT, dismiss_cookie_bar, shot

pytestmark = pytest.mark.mobile

SALE = "/portal/counter-sale/"
NUMBER = re.compile(r"NR-\d{4}-\d{6,}")
TILL_WAIT = 15000  # the poll is every 3 s


@pytest.fixture(scope="module")
def product() -> dict[str, Any]:
    return seed_counter_product(f"ZZE2E{int(time.time() * 1000) % 10**9}")


@pytest.fixture
def open_context(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int, **extra: Any) -> BrowserContext:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
            **extra,
        )
        contexts.append(context)
        return context

    yield _make
    for context in contexts:
        for page in context.pages:
            page.unroute_all(behavior="ignoreErrors")
        context.close()


def _real(errors: list[str]) -> list[str]:
    """Without the browser's own note for the 404 / 409 answers these flows ask for."""
    return [e for e in errors if "Failed to load resource" not in e]


@pytest.fixture
def till(open_context, e2e_base_url: str):
    """A signed-in new staff member at `width`: (page, console errors)."""

    def _make(width: int = 390) -> tuple[Page, list[str]]:
        email = seed_desk()
        page = open_context(width).new_page()
        errors = _watch_console(page)
        _login_as_owner(page, e2e_base_url, email, STAFF_PASSWORD)
        assert "/accounts/login" not in page.url, f"staff login failed: {page.url}"
        return page, errors

    return _make


def _add(page: Page, product: dict[str, Any]) -> None:
    page.locator("input[type=search][name=q]").first.fill(product["name"])
    chip = page.locator("#find-results .sa-chip", has_text=product["name"]).first
    chip.click()
    expect(page.locator("#ticket .sa-line", has_text=product["name"])).to_be_visible()


def _submit_paypal(page: Page) -> str:
    """The ticket is filled: choose PayPal QR, submit, wait for the QR in the counter page's
    dialog (owner 2026-12-29). Returns the number."""
    page.locator(".sa-method label:has(input[value=paypal])").click()
    button = page.locator("button.sa-complete")
    expect(button).to_have_text("Show PayPal QR", use_inner_text=True)
    with page_change(page):
        button.click()
    expect(page.locator("#pe-modal .sa-pp-qr svg")).to_be_visible(timeout=TILL_WAIT)
    assert page.url.endswith(SALE), page.url  # the counter page stays, its address plain
    subtitle = page.locator("#pe-modal .pe-dlg-title p").inner_text().strip()
    assert NUMBER.fullmatch(subtitle), subtitle
    return subtitle


def _open_waiting(page: Page) -> None:
    """The counter page's "Open it": the waiting sale's QR in the dialog."""
    page.locator(".sa-pp-waiting a", has_text="Open it").click()
    expect(page.locator("#pe-modal #cp-status")).to_be_visible()


def _sell(page: Page, base: str, product: dict[str, Any]) -> str:
    page.goto(f"{base}{SALE}", wait_until="networkidle")
    _add(page, product)
    return _submit_paypal(page)


def _pay_link(page: Page, base: str) -> str:
    link = page.locator(".sa-pp-link p").text_content() or ""
    parts = urlsplit(link.strip())
    assert parts.query.startswith("p="), "no pay link on the till"
    return f"{base}{parts.path}?{parts.query}"  # SITE_URL may name another host


class Phone:
    def __init__(self, page: Page, errors: list[str]) -> None:
        self.page, self.errors = page, errors

    def message(self, key: str) -> str:
        text = self.page.locator("[data-paypal]").get_attribute(f"data-{key}")
        assert text, f"data-{key} is empty"
        return text

    def tap_paypal(self) -> None:
        self.page.locator("#pp-stub-btn").click()

    def expect_status(self, text: str) -> None:
        expect(self.page.locator("[data-pp-status]")).to_have_text(text, timeout=60000)


@pytest.fixture
def phone(open_context):
    """The customer's phone (Italian) on the pay link, PayPal SDK stubbed. With `number` and
    `outcome` its create / capture calls are answered and the capture really books the money;
    without, they reach the server."""

    def _make(link: str, number: str = "", outcome: str = "", width: int = 390) -> Phone:
        page = open_context(width, locale="it-IT").new_page()
        errors = _watch_console(page)

        def paypal_host(route: Route) -> None:
            if route.request.url.split("?")[0] == "https://www.paypal.com/sdk/js":
                route.fulfill(status=200, content_type="application/javascript", body=STUB_SDK)
            else:
                route.abort("blockedbyclient")

        def create(route: Route) -> None:
            route.fulfill(
                status=201,
                content_type="application/json",
                body=json.dumps({"paypal_order_id": "E2E-PHONE"}),
            )

        def capture(route: Route) -> None:
            result = paypal_capture(number, outcome)
            route.fulfill(
                status=200, content_type="application/json", body=json.dumps({"result": result})
            )

        page.route(PP_HOST, paypal_host)
        if outcome:
            page.route(CREATE_URL, create)
            page.route(CAPTURE_URL, capture)
        response = page.goto(link, wait_until="load")
        assert response is not None and response.status == 200, response and response.status
        dismiss_cookie_bar(page)
        expect(page.locator("#pp-stub-btn")).to_be_visible()
        return Phone(page, errors)

    return _make


def _status(page: Page) -> Any:
    return page.locator("#cp-status")


# --- U1 to U4 ----------------------------------------------------------------------------------
def test_paid_sale_from_the_menu_to_the_receipt(till, phone, e2e_base_url, product):
    page, errors = till(1280)
    page.goto(f"{e2e_base_url}/portal/", wait_until="networkidle")
    page.evaluate("() => { window.__spa = 1; }")
    with page_change(page):
        click_menu(page, SALE)
    _add(page, product)
    number = _submit_paypal(page)  # U1
    assert page.evaluate("window.__spa === 1"), "the PayPal page was a reload"
    expect(_status(page)).to_contain_text("Waiting for payment")
    box = page.locator(".sa-pp-qr svg").bounding_box()
    assert box and box["width"] >= 220
    link = _pay_link(page, e2e_base_url)

    page.reload(wait_until="networkidle")  # U2
    _open_waiting(page)
    expect(page.locator("#cp-qr")).to_contain_text("QR already shown")
    expect(page.locator(".sa-pp-qr svg")).to_have_count(0)
    page.evaluate("() => { window.__spa = 1; }")

    customer = phone(link, number, "COMPLETED")  # U3: the old QR still works
    assert "p=" not in customer.page.url
    text = customer.page.locator("main").inner_text()
    assert number in text and "€25.00" in text
    assert product["name"] not in customer.page.content()
    expect(customer.page.locator("img.pp-logo")).to_be_visible()

    customer.tap_paypal()  # U4
    customer.expect_status(customer.message("msg-paid"))
    assert customer.message("msg-paid") != "Pagamento ricevuto, grazie!"
    expect(page.locator(".sa-pp-paid")).to_have_text("Paid. Give the goods.", timeout=TILL_WAIT)
    expect(page.locator(".sa-done-num")).to_have_text(number)
    assert page.evaluate("window.__spa === 1"), "going to the done page reloaded the till"
    page.get_by_role("link", name=re.compile("Receipt")).first.click()
    expect(page.locator("#report-modal [data-state=ready]")).to_have_count(1, timeout=20000)
    expect(page.frame_locator("#rm-frame").locator(".r-doc")).to_contain_text(number)
    assert counter_sale_facts(number)["status"] == "delivered"
    assert _real(errors) == [] and _real(customer.errors) == []


# --- U5 ----------------------------------------------------------------------------------------
def test_switch_to_cash_ends_the_phone_payment(till, phone, e2e_base_url, product):
    page, errors = till()
    number = _sell(page, e2e_base_url, product)
    customer = phone(_pay_link(page, e2e_base_url))  # its calls reach the real server
    page.locator("#cp-actions summary", has_text="Pay another way").click()
    page.locator("#cp-actions label", has_text="Cash").click()
    with page_change(page):
        page.locator("#cp-actions button", has_text="Complete sale").click()
    expect(page.locator(".sa-done-num")).to_have_text(number)
    customer.tap_paypal()  # the server answers 404: the grant died with the switch
    customer.expect_status(customer.message("msg-gone"))
    response = customer.page.reload(wait_until="load")
    assert response is not None and response.status == 404
    expect(customer.page.locator("main")).to_contain_text("Chiedi in negozio")
    assert _real(errors) == []


# --- U6 ----------------------------------------------------------------------------------------
def test_cancel_then_start_again_with_the_same_items(till, e2e_base_url, product):
    page, errors = till()
    number = _sell(page, e2e_base_url, product)
    page.evaluate("() => { window.__spa = 1; }")
    page.locator("#cp-actions summary", has_text="Cancel sale").click()
    page.locator("#cp-actions button", has_text="Yes, cancel the sale").click()  # in the dialog
    expect(_status(page)).to_contain_text("Sale cancelled. The items are back in stock.")
    assert counter_sale_facts(number)["status"] == "cancelled"
    with page_change(page):
        page.locator("#cp-actions a", has_text="Start again with the same items").click()
    expect(page.locator("#ticket .sa-line", has_text=product["name"])).to_be_visible()
    expect(page.locator("#sale-total")).to_have_text(re.compile(r"25[.,]00"))
    assert page.evaluate("window.__spa === 1") and _real(errors) == []


# --- U7 ----------------------------------------------------------------------------------------
def test_pending_payment_blocks_cancel_and_switch(till, phone, e2e_base_url, product):
    page, errors = till()
    number = _sell(page, e2e_base_url, product)
    customer = phone(_pay_link(page, e2e_base_url), number, "PENDING")
    customer.tap_paypal()
    customer.expect_status(customer.message("msg-pending"))
    assert "scriveremo" not in customer.message("msg-pending")
    expect(_status(page)).to_contain_text("PayPal is checking the payment", timeout=TILL_WAIT)
    expect(page.locator("#cp-actions summary")).to_have_count(0)
    expect(page.locator(".sa-pp-qr")).to_be_hidden()
    expect(page.locator("#cp-actions button", has_text="Check payment")).to_be_visible()
    assert counter_sale_facts(number)["status"] == "new"
    assert _real(errors) == []


# --- U8 ----------------------------------------------------------------------------------------
def test_an_expired_hold_shows_on_the_till_and_frees_the_stock(till, e2e_base_url, product):
    page, errors = till()
    number = _sell(page, e2e_base_url, product)
    held = counter_sale_facts(number)
    expire_counter_sale(number)
    expect(_status(page)).to_contain_text("Time is over. Nothing was paid.", timeout=TILL_WAIT)
    after = counter_sale_facts(number)
    assert after["status"] == "expired" and after["reserved"] == held["reserved"] - 1
    assert after["on_hand"] == held["on_hand"]
    expect(page.locator("#cp-actions a", has_text="Start again")).to_be_visible()
    assert _real(errors) == []


# --- U9, U10 -----------------------------------------------------------------------------------
def test_an_open_sale_is_found_again_and_reads_as_waiting(till, e2e_base_url, product):
    page, errors = till()
    number = _sell(page, e2e_base_url, product)
    page.goto(f"{e2e_base_url}{SALE}", wait_until="networkidle")  # U9
    row = page.locator(".sa-pp-strip a.sa-pp-row", has_text=number)
    expect(row).to_contain_text("Waiting")
    row.click()  # opens in the dialog, the counter page stays
    expect(page.locator("#pe-modal .pe-dlg-title p")).to_have_text(number)
    expect(page.locator("#pe-modal #cp-status")).to_contain_text("Waiting for payment")
    assert page.url.endswith(SALE)

    page.goto(f"{e2e_base_url}/portal/orders/?q={number}", wait_until="networkidle")  # U10
    expect(page.locator("main")).to_contain_text("Waiting for PayPal")
    page.goto(f"{e2e_base_url}/portal/orders/{number}/", wait_until="networkidle")
    expect(page.locator("#store-note")).to_contain_text("Waiting for PayPal")
    expect(page.locator("main")).not_to_contain_text("already paid and delivered")
    assert _real(errors) == []


# --- U12, U13 ----------------------------------------------------------------------------------
def test_back_then_a_cash_sale_needs_the_confirmation(till, e2e_base_url, product):
    page, errors = till()
    page.goto(f"{e2e_base_url}{SALE}", wait_until="networkidle")
    expect(page.locator(".sa-pp-waiting")).to_have_count(0)
    _add(page, product)
    number = _submit_paypal(page)
    with page_change(page):  # closing the dialog loads the counter page behind it again
        page.locator("#pe-modal [data-pe-close]").click()
    expect(page.locator(".sa-pp-waiting")).to_contain_text(number)
    if page.locator("#ticket .sa-line").count() == 0:
        _add(page, product)
    button = page.locator("button.sa-complete")
    with page_change(page):
        button.click()  # cash is preselected
    expect(page.locator("body")).to_contain_text("is still waiting")
    expect(page.locator(".sa-done")).to_have_count(0)
    page.locator(".sa-pp-check").click()  # the error toast is still up
    with page_change(page):
        button.click()
    expect(page.locator(".sa-done")).to_be_visible()
    assert page.locator(".sa-done-num").inner_text().strip() != number
    expect(page.locator(".sa-pp-paid")).to_have_count(0)  # an ordinary cash sale (U12)
    assert _real(errors) == []


# --- the error toast and the sticky button -------------------------------------------------------
# True when no point of the element that is on screen lies under a toast
CLEAR_OF_TOASTS = """(el) => {
  const r = el.getBoundingClientRect();
  return [[0.5, 0.5], [0.05, 0.2], [0.95, 0.8], [0.95, 0.2], [0.05, 0.8]].every(([fx, fy]) => {
    const hit = document.elementFromPoint(r.left + r.width * fx, r.top + r.height * fy);
    return !hit || !hit.closest(".p-toasts");
  });
}"""


@pytest.mark.parametrize("width", WIDTHS)
def test_a_toast_never_covers_the_button_or_the_notice(
    till, e2e_base_url, product, screenshot_dir, width
):
    page, _errors = till(width)
    number = _sell(page, e2e_base_url, product)
    page.goto(f"{e2e_base_url}{SALE}", wait_until="networkidle")
    _add(page, product)
    button = page.locator("button.sa-complete")
    with page_change(page):
        button.click()  # refused: the first sale is waiting
    toast = page.locator(".p-toasts li")
    expect(toast).to_contain_text("is still waiting")
    page.wait_for_timeout(500)  # the toast has slid in
    for control in ("a.btn", "form .btn", ".sa-pp-check"):
        assert page.locator(f".sa-pp-waiting {control}").evaluate(CLEAR_OF_TOASTS), control
    shot(page, screenshot_dir, f"fix2-toast-top-{width}")
    end = page.evaluate("document.documentElement.scrollHeight - innerHeight")
    covered = []
    for y in [*range(0, end, 80), end]:
        page.evaluate("(y) => window.scrollTo(0, y)", y)
        if not button.evaluate(CLEAR_OF_TOASTS):
            covered.append(y)
    assert not covered, f"a toast covers the button at scroll {covered} of {end}"
    shot(page, screenshot_dir, f"fix2-toast-end-{width}")
    button.click(trial=True, timeout=5000)
    expect(toast).to_be_visible()
    assert number


# --- a QR that can no longer be used -------------------------------------------------------------
def test_a_denied_payment_offers_a_new_qr(till, phone, e2e_base_url, product, screenshot_dir):
    page, errors = till()
    number = _sell(page, e2e_base_url, product)
    customer = phone(_pay_link(page, e2e_base_url), number, "PENDING")
    customer.tap_paypal()
    expect(_status(page)).to_contain_text("PayPal is checking the payment", timeout=TILL_WAIT)
    paypal_deny(number)
    expect(page.locator("#cp-qr")).to_contain_text("A new QR is needed.", timeout=TILL_WAIT)
    expect(page.locator(".sa-pp-qr svg")).to_have_count(0)
    shot(page, screenshot_dir, "fix2-new-qr-390")
    page.locator("#cp-qr button", has_text="New QR").click()
    expect(page.locator(".sa-pp-qr svg")).to_be_visible(timeout=TILL_WAIT)
    assert _real(errors) == []


def test_a_capture_that_finds_no_grant_does_not_call_the_qr_dead(
    till, phone, e2e_base_url, product
):
    page, _errors = till()
    number = _sell(page, e2e_base_url, product)
    customer = phone(_pay_link(page, e2e_base_url), number, "COMPLETED")
    customer.page.route(
        CAPTURE_URL,
        lambda route: route.fulfill(status=404, content_type="application/json", body="{}"),
    )
    customer.tap_paypal()
    customer.expect_status(customer.message("msg-check"))
    assert customer.message("msg-check") != customer.message("msg-gone")


# --- a tap that gets no answer -------------------------------------------------------------------
def test_a_failed_tap_says_so_and_a_failed_poll_does_not(till, e2e_base_url, product):
    page, _errors = till()
    _sell(page, e2e_base_url, product)
    banner = page.locator(".nav-alert")
    page.context.set_offline(True)
    page.wait_for_timeout(4000)  # a poll has failed
    expect(banner).to_have_count(0)
    page.locator("#cp-actions button", has_text="Check payment").click()
    expect(banner).to_contain_text("Connection lost")
    page.context.set_offline(False)
    for path, button in (("check", "#cp-actions button"), ("qr", "#cp-qr button")):
        page.reload(wait_until="networkidle")
        expect(banner).to_have_count(0)
        _open_waiting(page)
        failing = re.compile(rf"/paypal/[^/]+/{path}/\?modal=1$")
        page.route(failing, lambda route: route.fulfill(status=500, body="boom"))
        page.locator(button, has_text="Check payment" if path == "check" else "New QR").click()
        expect(banner).to_contain_text("error (500)")


# --- a QR replaced from another tab -------------------------------------------------------------
def test_a_new_qr_in_another_tab_replaces_the_dead_image(till, e2e_base_url, product):
    page, errors = till()
    number = _sell(page, e2e_base_url, product)
    other = page.context.new_page()
    other_errors = _watch_console(other)
    other.goto(f"{e2e_base_url}{SALE}?paypal={number}", wait_until="networkidle")
    with other.expect_response(lambda r: "/qr/" in r.url):
        other.locator("#cp-qr button", has_text="New QR").click()
    expect(other.locator(".sa-pp-qr svg")).to_be_visible()
    expect(page.locator("#cp-qr")).to_contain_text("QR already shown", timeout=TILL_WAIT)
    expect(page.locator(".sa-pp-qr svg")).to_have_count(0)
    other.wait_for_timeout(7000)  # two polls: the tab that made the QR keeps its image
    expect(other.locator(".sa-pp-qr svg")).to_be_visible()
    assert _real(errors) == [] and _real(other_errors) == []


# --- layout ------------------------------------------------------------------------------------
@pytest.mark.parametrize("width", WIDTHS)
def test_layout_of_the_till_and_the_phone(
    till, phone, e2e_base_url, product, screenshot_dir, width
):
    page, errors = till(width)
    number = _sell(page, e2e_base_url, product)
    problems = page.evaluate(CHECK_JS, limits(width, portal=True))
    shot(page, screenshot_dir, f"pp24-till-qr-{width}")
    for summary in ("Pay another way", "Cancel sale"):
        page.locator("#cp-actions summary", has_text=summary).click()
    problems += page.evaluate(CHECK_JS, limits(width, portal=True))

    customer = phone(_pay_link(page, e2e_base_url), width=width)
    problems += customer.page.evaluate(CHECK_JS, limits(width, portal=False))
    shot(customer.page, screenshot_dir, f"pp24-phone-{width}")

    page.goto(f"{e2e_base_url}{SALE}", wait_until="networkidle")
    expect(page.locator(".sa-pp-waiting")).to_contain_text(number)
    problems += page.evaluate(CHECK_JS, limits(width, portal=True))
    shot(page, screenshot_dir, f"pp24-counter-{width}")
    problems += errors + customer.errors
    assert not problems, "\n  ".join(problems)
