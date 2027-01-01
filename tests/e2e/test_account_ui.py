"""Customer accounts in a real browser (plan-007 T78): login, account home, orders, an owned
order page, profile, addresses, settings, receipt, confirm, privacy export / delete, checkout
with saved addresses, and the wishlist sync. Per page and width (360 / 390 / 768 / 1280): no
horizontal scroll, taps >= 44 px, no console errors. Screenshots go to .x/.tmp/ui-plan007/.

Needs the e2e server with CUSTOMER_ACCOUNTS_ENABLED and a demo customer with one online order
(`manage.py create_demo_customer` + an order for that user; see .x/.tmp/seed_customer.py), and
E2E_CUSTOMER_EMAIL / E2E_CUSTOMER_PASSWORD. Run with `-m mobile`. The cancel-request and wishlist
tests really submit forms / POST JSON, which proves CSRF works with the page's Referrer-Policy.
"""

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect
from test_checkout_ui import add_first_buyable
from test_mobile_layout import CHECK_JS, WIDTHS, _watch_console, limits

pytestmark = pytest.mark.mobile

SHOTS = Path(__file__).resolve().parents[2] / ".x" / ".tmp" / "ui-plan007"


def _shoot(page: Page, name: str, width: int) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{name}-{width}.png"
    page.screenshot(path=str(path), full_page=True)
    return str(path)


def _check(page: Page, name: str, width: int, errors: list[str]) -> None:
    problems = page.evaluate(CHECK_JS, limits(width, portal=False)) + errors
    shot = _shoot(page, name, width) if width in (360, 1280) or problems else ""
    assert not problems, f"{name} @ {width}px ({shot}):\n  " + "\n  ".join(problems)


def _order_path(page: Page, base: str) -> str:
    """The newest order that is still open (a delivered one has no cancel form)."""
    page.goto(f"{base}/it/account/ordini/", wait_until="networkidle")
    links = page.locator("a[href*='/it/ordine/']")
    paths = sorted({re.sub(r"\?.*$", "", str(a.get_attribute("href"))) for a in links.all()})
    assert paths, "the demo customer has no order (run the seed)"
    for path in reversed(paths):
        page.goto(base + path, wait_until="networkidle")
        if page.locator("details.acct-confirm").count():
            return path
    return paths[-1]


STATIC_PAGES = [
    ("account-home", "/it/account/"),
    ("account-orders", "/it/account/ordini/"),
    ("account-profile", "/it/account/profilo/"),
    ("account-addresses", "/it/account/indirizzi/"),
    ("account-address-new", "/it/account/indirizzi/nuovo/"),
    ("account-settings", "/it/account/impostazioni/"),
    ("account-confirm", "/it/account/conferma/"),
    ("account-export", "/it/account/privacy/esporta/"),
    ("account-delete", "/it/account/privacy/elimina/"),
]


@pytest.mark.parametrize("width", WIDTHS)
def test_login_page(browser, e2e_base_url: str, width: int) -> None:
    context = browser.new_context(
        viewport={"width": width, "height": 800}, has_touch=width < 768, is_mobile=width < 768
    )
    page = context.new_page()
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/it/accedi/", wait_until="networkidle")
    page.locator("details.auth-email > summary").scroll_into_view_if_needed()
    _check(page, "login", width, errors)
    context.close()


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize(("name", "path"), STATIC_PAGES, ids=[n for n, _ in STATIC_PAGES])
def test_account_page(make_customer_page, e2e_base_url: str, name: str, path: str, width: int):
    page = make_customer_page(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}{path}", wait_until="networkidle")
    assert page.url.rstrip("/").endswith(path.rstrip("/").split("?")[0]), page.url
    _check(page, name, width, errors)


@pytest.mark.parametrize("width", WIDTHS)
def test_order_page_receipt_and_cancel_form(make_customer_page, e2e_base_url: str, width: int):
    page = make_customer_page(width)
    errors = _watch_console(page)
    order = _order_path(page, e2e_base_url)
    page.goto(f"{e2e_base_url}{order}", wait_until="networkidle")
    summary = page.locator("details.acct-confirm > summary")
    expect(summary).to_be_visible()
    summary.click()
    expect(page.locator("details.acct-confirm textarea")).to_be_visible()
    _check(page, "order-owner", width, errors)
    page.goto(f"{e2e_base_url}{order}ricevuta/", wait_until="networkidle")
    assert "/ricevuta/" in page.url, page.url
    _check(page, "receipt", width, errors)


@pytest.mark.parametrize("width", WIDTHS)
def test_checkout_with_saved_addresses(make_customer_page, e2e_base_url: str, width: int):
    page = make_customer_page(width)
    errors = _watch_console(page)
    add_first_buyable(page, e2e_base_url)
    page.goto(f"{e2e_base_url}/it/cassa/", wait_until="networkidle")
    if page.locator("#co-form").count() == 0:
        pytest.skip("checkout is closed on this server")
    expect(page.locator("#id_email")).to_have_attribute("readonly", "")
    assert page.locator("input[name='saved_address']").count() >= 1, "no saved-address cards"
    _check(page, "checkout-customer", width, errors)


def test_cancel_request_submits_in_a_real_browser(make_customer_page, e2e_base_url: str):
    """A real POST (Origin header sent): CSRF must accept it and the pill must appear."""
    page = make_customer_page(390)
    order = _order_path(page, e2e_base_url)
    page.goto(f"{e2e_base_url}{order}", wait_until="networkidle")
    summary = page.locator("details.acct-confirm > summary")
    if summary.count() == 0:
        pytest.skip("cancellation already requested on this order")
    summary.click()
    page.fill("details.acct-confirm textarea", "e2e: changed my mind")
    with page.expect_response(lambda r: "richiesta-annullamento" in r.url) as info:
        page.locator("details.acct-confirm button[type='submit']").click()
    assert info.value.status in (200, 303), info.value.status
    page.wait_for_load_state("networkidle")
    assert "403" not in page.title()
    expect(page.locator("details.acct-confirm")).to_have_count(0)
    _shoot(page, "order-cancel-requested", 390)


@pytest.mark.parametrize("width", [360, 1280])
def test_wishlist_sync_login_and_logout(
    browser, e2e_base_url: str, customer_credentials, width: int
) -> None:
    context = browser.new_context(
        viewport={"width": width, "height": 800}, has_touch=width < 768, is_mobile=width < 768
    )
    page = context.new_page()
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}/it/negozio/", wait_until="networkidle")
    heart = page.locator("#shop-grid .pc-fav").first
    heart.click()
    assert heart.get_attribute("aria-pressed") == "true"
    # log in: the guest hearts merge into the account list
    page.goto(f"{e2e_base_url}/it/accedi/", wait_until="networkidle")
    if page.locator("details.auth-email[open]").count() == 0:
        page.locator("details.auth-email > summary").click()
    page.fill("#id_login", customer_credentials[0])
    page.fill("#id_password", customer_credentials[1])
    with page.expect_navigation():
        page.locator("details.auth-email form button[type='submit']").click()
    page.goto(f"{e2e_base_url}/it/preferiti/", wait_until="networkidle")
    expect(page.locator("[data-wishlist] .pc").first).to_be_visible()
    _shoot(page, "wishlist-customer", width)
    server_ids = page.evaluate(
        "fetch('/it/preferiti/sincronizza/', {credentials:'same-origin'}).then(r=>r.json())"
    )
    assert server_ids["count"] >= 1
    # log out: the local list must be cleared on this device
    page.goto(f"{e2e_base_url}/it/account/", wait_until="networkidle")
    if width < 768:
        page.locator("form.acct-logout button, .acct-logout button").first.click()
    else:
        page.locator("form.acct-logout button, .acct-logout button").first.click()
    page.wait_for_load_state("networkidle")
    page.goto(f"{e2e_base_url}/it/preferiti/", wait_until="networkidle")
    assert page.evaluate("(localStorage.getItem('nr-wish') || '[]')") in ("[]", "")
    expect(page.locator("[data-wishlist-empty]")).to_be_visible()
    assert not errors, errors
    context.close()
