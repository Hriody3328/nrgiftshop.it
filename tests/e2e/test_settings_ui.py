"""Portal settings screens in a real browser (plan-017 Build A): layout and data entry.

Layout: Shop info, Shipping, Payments and Payments history at 360 / 390 / 768 / 1280 px.
Data entry: deposit change + history, stale 409, money comma, COD CAP list, double tap on Save.
Every test that changes a setting puts the old value back in `finally`.

Needs a running server with the e2e database and an owner (see conftest.py):

    E2E_BASE_URL=http://localhost:8001 uv run pytest tests/e2e/test_settings_ui.py \\
      -m mobile --browser-channel chrome -q
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page
from spa import page_change
from test_mobile_layout import CHECK_JS, WIDTHS, _login_as_owner, _watch_console, limits

pytestmark = pytest.mark.mobile

HEIGHT = 800
PAGES = [
    "/portal/settings-shop/",
    "/portal/settings-shipping/",
    "/portal/settings-payments/",
    "/portal/settings-payments/history/",
]
PAYMENTS = "/portal/settings-payments/"
SHIPPING = "/portal/settings-shipping/"
SAVE = "button.p-save"


@pytest.fixture
def new_page(browser: Browser) -> Iterator:
    contexts: list[BrowserContext] = []

    def _make(width: int) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": HEIGHT},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        return context.new_page()

    yield _make
    for context in contexts:
        context.close()


@pytest.fixture
def owner(new_page, e2e_base_url: str, owner_credentials):
    """A logged-in 360 px owner page plus the password (for the re-authentication prompt)."""

    def _make(width: int = 360) -> Page:
        page = new_page(width)
        _login_as_owner(page, e2e_base_url, *owner_credentials)
        assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"
        return page

    return _make


def _tap_save(page: Page) -> None:
    if page.evaluate("'ontouchstart' in window"):
        page.locator(SAVE).tap()
    else:
        page.locator(SAVE).click()


def _reauth_if_asked(page: Page, password: str) -> None:
    page.wait_for_load_state("networkidle")
    if "/accounts/reauthenticate" in page.url:
        page.fill("input[name='password']", password)
        with page_change(page):
            page.locator("form:has(input[name='password']) button[type='submit']").first.click()
        page.wait_for_load_state("networkidle")


def _save(page: Page, password: str) -> None:
    """Tap Save; if the money screen asks for the password first, enter it (POST is replayed)."""
    with page_change(page):
        _tap_save(page)
    _reauth_if_asked(page, password)


def _set_and_save(page: Page, base: str, path: str, password: str, values: dict[str, str]) -> None:
    page.goto(f"{base}{path}", wait_until="networkidle")
    for selector, value in values.items():
        page.fill(selector, value)
    _save(page, password)


def _without_hidden_file_inputs(page: Page, problems: list[str]) -> list[str]:
    """A file input hidden behind its big visible <label> (camera / gallery tile) is not a tap
    target: drop its problems only when that label is on screen and tall enough to tap."""
    kept = []
    for problem in problems:
        match = re.search(r"input#(\w+)", problem)
        if match:
            label = page.locator(f"label[for='{match.group(1)}']").first
            box = label.bounding_box() if label.count() and label.is_visible() else None
            if (
                page.locator(f"#{match.group(1)}").get_attribute("type") == "file"
                and box
                and box["height"] >= 44
            ):
                continue
        kept.append(problem)
    return kept


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("path", PAGES)
def test_settings_page_layout(
    owner, e2e_base_url: str, screenshot_dir: Path, path: str, width: int
) -> None:
    page = owner(width)
    errors = _watch_console(page)
    page.goto(f"{e2e_base_url}{path}", wait_until="networkidle")
    slug = re.sub(r"[^a-z0-9]+", "_", path.strip("/").lower())
    page.screenshot(path=str(screenshot_dir / f"settings-{slug}-{width}.png"), full_page=True)
    problems = _without_hidden_file_inputs(
        page, page.evaluate(CHECK_JS, limits(width, portal=True))
    )
    problems += errors
    assert not problems, f"{path} @ {width}px:\n  " + "\n  ".join(problems)


def test_deposit_change_is_saved_and_logged(owner, e2e_base_url: str, owner_credentials) -> None:
    password = owner_credentials[1]
    page = owner(360)
    try:
        _set_and_save(page, e2e_base_url, PAYMENTS, password, {"#id_deposit_pct": "35"})
        page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        assert page.input_value("#id_deposit_pct") == "35"
        page.goto(f"{e2e_base_url}{PAYMENTS}history/", wait_until="networkidle")
        assert "30 → 35" in page.locator("body").inner_text()
    finally:
        _set_and_save(page, e2e_base_url, PAYMENTS, password, {"#id_deposit_pct": "30"})
    page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
    assert page.input_value("#id_deposit_pct") == "30"


def test_stale_payments_form_is_refused(owner, e2e_base_url: str, owner_credentials) -> None:
    password = owner_credentials[1]
    first = owner(390)
    second = first.context.new_page()
    try:
        first.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        second.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        first.fill("#id_deposit_pct", "31")
        _save(first, password)
        assert "/accounts/reauthenticate" not in first.url
        second.fill("#id_deposit_pct", "32")
        _save(second, password)
        banner = second.locator(".p-alert").inner_text()
        assert re.search(r"someone else|qualcun altro", banner), banner  # IT or EN banner
        assert re.search(r"Nothing was saved|stato salvato nulla", banner), banner
        second.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        assert second.input_value("#id_deposit_pct") == "31"
    finally:
        _set_and_save(first, e2e_base_url, PAYMENTS, password, {"#id_deposit_pct": "30"})
    first.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
    assert first.input_value("#id_deposit_pct") == "30"


def test_express_fee_accepts_a_comma(owner, e2e_base_url: str, owner_credentials) -> None:
    password = owner_credentials[1]
    page = owner(360)
    try:
        _set_and_save(page, e2e_base_url, SHIPPING, password, {"#id_express-fee": "10,90"})
        page.goto(f"{e2e_base_url}{SHIPPING}", wait_until="networkidle")
        assert page.input_value("#id_express-fee") == "10.90"
    finally:
        _set_and_save(page, e2e_base_url, SHIPPING, password, {"#id_express-fee": "9.90"})
    page.goto(f"{e2e_base_url}{SHIPPING}", wait_until="networkidle")
    assert page.input_value("#id_express-fee") == "9.90"


def test_cod_caps_count_and_bad_cap(owner, e2e_base_url: str, owner_credentials) -> None:
    password = owner_credentials[1]
    page = owner(390)
    try:
        _set_and_save(
            page, e2e_base_url, PAYMENTS, password, {"#id_cod_caps": "50122\n50123, 50124"}
        )
        page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        assert "3 CAP" in page.locator(".p-capcount").inner_text()
        _set_and_save(page, e2e_base_url, PAYMENTS, password, {"#id_cod_caps": "50122\n50123"})
        page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        assert "2 CAP" in page.locator(".p-capcount").inner_text()
        # an invalid CAP: the error sits inside the CAP field, nothing is saved
        _set_and_save(page, e2e_base_url, PAYMENTS, password, {"#id_cod_caps": "5012"})
        field = page.locator(".fld:has(#id_cod_caps)")
        assert field.locator(".err").count() >= 1, page.locator("body").inner_text()
        page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        assert "2 CAP" in page.locator(".p-capcount").inner_text()
    finally:
        _set_and_save(page, e2e_base_url, PAYMENTS, password, {"#id_cod_caps": ""})
    page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
    assert page.input_value("#id_cod_caps") == ""


def test_double_tap_on_save_does_not_conflict(owner, e2e_base_url: str, owner_credentials) -> None:
    password = owner_credentials[1]
    page = owner(360)
    try:
        page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        page.fill("#id_deposit_pct", "33")
        with page_change(page):
            page.locator(SAVE).dblclick()
        _reauth_if_asked(page, password)
        body = page.locator("body").inner_text()
        assert not re.search(r"someone else|qualcun altro", body), body
        page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
        assert page.input_value("#id_deposit_pct") == "33"
    finally:
        _set_and_save(page, e2e_base_url, PAYMENTS, password, {"#id_deposit_pct": "30"})
    page.goto(f"{e2e_base_url}{PAYMENTS}", wait_until="networkidle")
    assert page.input_value("#id_deposit_pct") == "30"
