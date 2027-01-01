"""The portal and the shop on two addresses, in a real browser (plan-028).

Needs a server started with a portal address, and both addresses here:

    E2E_PORTAL_URL=http://portal.localhost:8001 python manage.py runserver 127.0.0.1:8001
    E2E_BASE_URL=http://localhost:8001 E2E_PORTAL_URL=http://portal.localhost:8001 pytest ...
"""

import os
import re
from urllib.parse import urlsplit

import pytest

pytestmark = pytest.mark.mobile

PORTAL = os.environ.get("E2E_PORTAL_URL", "").rstrip("/")
WIDTHS = [360, 390, 768, 1280]
MENU = ("", "orders/", "products/", "payments/review/", "offers/", "pages/", "banners/", "users/")


@pytest.fixture(autouse=True)
def split_server():
    if not PORTAL:
        pytest.skip("E2E_PORTAL_URL is not set: the server runs on one address")


@pytest.fixture
def page(browser, width):
    context = browser.new_context(viewport={"width": width, "height": 900}, locale="en-GB")
    page = context.new_page()
    page.problems = []
    page.on("pageerror", lambda e: page.problems.append(str(e)))
    page.on(
        "console",
        lambda m: (
            page.problems.append(m.text) if m.type == "error" and "404" not in m.text else None
        ),
    )
    yield page
    context.close()


def _login(page, credentials):
    page.fill("#id_login", credentials[0])
    page.fill("#id_password", credentials[1])
    page.locator("form.auth-form button[type=submit]").click()
    page.wait_for_url(f"{PORTAL}/portal/")


def _fits(page):
    return page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


def _hosts(page):
    links = page.eval_on_selector_all(
        "a[href], form[action]", "e => e.map(x => x.href || x.action)"
    )
    return {urlsplit(x).netloc for x in links if str(x).startswith("http")}


def _paths(page):
    links = page.eval_on_selector_all(
        "a[href], form[action]", "e => e.map(x => x.href || x.action)"
    )
    return [urlsplit(x).path for x in links if str(x).startswith("http")]


@pytest.mark.parametrize("width", WIDTHS)
def test_portal_is_a_site_of_its_own(page, e2e_base_url, owner_credentials, width):
    page.goto(f"{PORTAL}/")
    assert page.url.startswith(f"{PORTAL}/accounts/login/") and _fits(page)
    _login(page, owner_credentials)

    shop = page.context.new_page()  # the same browser, the shop beside it
    shop.goto(f"{e2e_base_url}/en/")
    assert shop.locator('a[aria-label="Log in"]').count() >= 1  # a guest there
    assert "/portal" not in shop.content()
    shop.goto(f"{e2e_base_url}/portal/")
    assert shop.locator("h1").inner_text() in ("Page not found", "Pagina non trovata")

    for path in MENU:
        page.goto(f"{PORTAL}/portal/{path}")
        assert page.locator("main h1").first.is_visible(), path
        assert _hosts(page) <= {urlsplit(PORTAL).netloc}, path
        assert not [p for p in _paths(page) if re.match(r"/($|it/|en/)", p)], path

    page.goto(f"{PORTAL}/it/")
    assert "Page not found" in page.locator("h1").inner_text() and _fits(page)
    page.get_by_role("link", name="Back to the portal").click()
    page.wait_for_url(f"{PORTAL}/portal/")

    page.goto(f"{PORTAL}/accounts/logout/")
    page.locator("main form button").first.click()
    page.wait_for_url(f"{PORTAL}/accounts/login/")
    assert page.locator("#id_password").is_visible() and _fits(page)
    assert page.problems == []


@pytest.mark.parametrize("width", [360, 1280])
def test_both_logins_live_side_by_side(page, e2e_base_url, owner_credentials, width):
    customer = os.environ.get("E2E_CUSTOMER_EMAIL"), os.environ.get("E2E_CUSTOMER_PASSWORD")
    if not all(customer):
        pytest.skip("no customer credentials")
    page.goto(f"{PORTAL}/")
    _login(page, owner_credentials)
    shop = page.context.new_page()
    shop.goto(f"{e2e_base_url}/en/login/")
    if not shop.locator("#id_login").is_visible():
        shop.locator("details.auth-email > summary").click()
    shop.fill("#id_login", owner_credentials[0])  # the owner's own password, on the shop
    shop.fill("#id_password", owner_credentials[1])
    shop.locator("#id_password").press("Enter")
    shop.wait_for_load_state()
    assert "/login/" in shop.url and "not correct" in shop.locator("main").inner_text()
    if not shop.locator("#id_login").is_visible():
        shop.locator("details.auth-email > summary").click()
    shop.fill("#id_login", customer[0])
    shop.fill("#id_password", customer[1])
    shop.locator("#id_password").press("Enter")
    shop.wait_for_url(re.compile(r"/(en|it)/account/|/it/il-mio|/it/conto"))
    page.goto(f"{PORTAL}/accounts/logout/")
    page.locator("main form button").first.click()
    page.wait_for_url(f"{PORTAL}/accounts/login/")
    shop.reload()
    assert "login" not in shop.url and "accedi" not in shop.url  # still signed in
