"""Checkout in a real browser (plan-005 Build B4): layout at 360 / 390 / 768 / 1280 px, a guest
sees only option A, pickup hides the address, an A order ends on the "Order received" page with
the pay section (the e2e server has PayPal configured with dummy keys since plan-006).

Needs the e2e server (dev settings: cart on, checkout dev preview on) seeded with
`seed_demo_catalogue` and `seed_demo_stock`. Run with `-m mobile`. Placing an order uses up the
per-IP open-order limit (3) and the checkout rate limit: the order test is last in this file, and
a second run in a row may see the limit page (clear the `core_ratebucket` rows and expire the
demo orders first).
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, expect
from test_mobile_layout import CHECK_JS, WIDTHS, _watch_console, limits
from test_storefront_ui import HEIGHT, dismiss_cookie_bar, shot

pytestmark = pytest.mark.mobile

PHONE = 360


@pytest.fixture
def shopper(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        page = context.new_page()
        page.errors = _watch_console(page)  # type: ignore[attr-defined]
        return page

    yield _make
    for context in contexts:
        context.close()


def add_first_buyable(page: Page, base: str) -> None:
    """Put one unit of the first seeded product that can be bought into this session's cart."""
    page.goto(f"{base}/it/negozio/", wait_until="networkidle")
    slugs = list(dict.fromkeys(re.findall(r'href="(/it/prodotto/[^"/]+/)"', page.content())))
    for slug in slugs[:12]:
        page.goto(f"{base}{slug}", wait_until="networkidle")
        button = page.locator("[data-add-btn]:not([disabled])")
        if button.count() == 0:
            continue
        variant = page.locator("input[name=variant_id]").first.input_value()
        token = page.locator("input[name=csrfmiddlewaretoken]").first.input_value()
        response = page.request.post(
            f"{base}/it/carrello/articoli/",
            form={"variant_id": variant, "qty": "1", "csrfmiddlewaretoken": token},
            headers={"Referer": page.url},
        )
        if response.status in (200, 303):
            return
    pytest.skip("no seeded product can be added to the cart")


def open_checkout(page: Page, base: str) -> None:
    add_first_buyable(page, base)
    page.goto(f"{base}/it/cassa/", wait_until="networkidle")
    dismiss_cookie_bar(page)
    if page.locator("#co-form").count() == 0:
        pytest.skip("checkout is closed on this server (ORDERS_CHECKOUT_OPEN / dev preview off)")


@pytest.mark.parametrize("width", WIDTHS)
def test_checkout_page_is_clean(shopper, e2e_base_url: str, screenshot_dir: Path, width: int):
    page = shopper(width)
    open_checkout(page, e2e_base_url)
    problems = page.evaluate(CHECK_JS, limits(width, portal=False)) + page.errors
    assert not problems, (
        f"checkout @ {width}px ({shot(page, screenshot_dir, f'checkout-{width}')}):\n  "
        + "\n  ".join(problems)
    )
    box = page.locator("#co-submit").bounding_box()
    assert box and box["height"] >= 48


def test_guest_sees_only_option_a_enabled(shopper, e2e_base_url: str):
    page = shopper(PHONE)
    open_checkout(page, e2e_base_url)
    assert page.locator("#id_opt_A").is_enabled()
    assert page.locator("#id_opt_B").is_disabled() and page.locator("#id_opt_C").is_disabled()
    expect(page.locator("#co-options")).to_contain_text("Accedi")


def test_pickup_hides_the_address_block(shopper, e2e_base_url: str):
    page = shopper(PHONE)
    open_checkout(page, e2e_base_url)
    expect(page.locator("#co-address")).to_be_visible()
    page.locator("label[for=id_delivery_pickup]").click()
    expect(page.locator("#co-address")).to_be_hidden()
    page.wait_for_load_state("networkidle")  # the re-quote swapped the summary
    page.locator("label[for=id_delivery_standard]").click()
    expect(page.locator("#co-address")).to_be_visible()


def test_zz_an_a_order_ends_on_the_pay_section(shopper, e2e_base_url: str, screenshot_dir: Path):
    # Since plan-006 the e2e server runs with PayPal "configured" (dummy keys, fake client), so
    # an A order ends on "Order received" with the pay section. The not-configured page is
    # covered by the unit tests. Every PayPal host is aborted: no real PayPal call may happen.
    page = shopper(PHONE)
    paypal_hits: list[str] = []

    def _block(route) -> None:
        paypal_hits.append(route.request.url)
        route.abort()

    page.route(re.compile(r"^https://([a-z0-9-]+\.)*paypal(objects)?\.com/"), _block)
    open_checkout(page, e2e_base_url)
    page.fill("#id_email", "e2e-buyer@example.it")
    page.fill("#id_name", "Mario Rossi")
    page.fill("#id_street", "Via Roma 1")
    page.fill("#id_cap", "50100")
    page.wait_for_load_state("networkidle")
    page.fill("#id_city", "Firenze")
    page.fill("#id_province", "FI")
    page.locator("#id_accept_terms").check()
    with page.expect_navigation():
        page.locator("#co-submit").click()
    assert "/cassa/fatto/" in page.url, (
        f"{page.url} ({shot(page, screenshot_dir, 'checkout-done')})"
    )
    expect(page.locator("main h1")).to_contain_text("Ordine ricevuto")
    expect(page.locator("main [data-paypal]")).to_have_count(1)
    assert page.locator("main form").count() == 0
    assert all("/sdk/js" in url for url in paypal_hits), paypal_hits
    shot(page, screenshot_dir, "checkout-done-360")
