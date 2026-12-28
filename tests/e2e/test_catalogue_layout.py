"""Catalogue layout and flow checks (plan-002 T27) at 360, 390, 768 and 1280 px.

Pages: /portal/products/, /portal/products/?view=site, the first product's edit page,
/portal/products/new/ and /portal/categories/. Per page and width: no horizontal scroll,
tap targets >= 44 px, form fields >= 16 px, no console errors. Screenshots go to .x/.tmp/e2e/.

Needs a running server with a seeded catalogue and an owner:

    manage.py seed_demo_catalogue --images=placeholder
    manage.py create_owner --email ... --password ...

Run with the bundled Chromium (CI) or the system Chrome (local PC):

    E2E_OWNER_EMAIL=... E2E_OWNER_PASSWORD=... \\
      uv run pytest tests/e2e/test_catalogue_layout.py -m mobile --browser-channel chrome -q

Without `-m mobile` the tests are skipped (see conftest.py); they also skip when the server is
not reachable.

The edit flow renames one seeded product and restores the name in a `finally` block; it is the
only data change these tests make.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from editor import italian_tab
from playwright.sync_api import Browser, BrowserContext, Page
from spa import page_change
from test_mobile_layout import (
    CHECK_JS,
    WIDTHS,
    _login_as_owner,
    _watch_console,
    limits,
)

pytestmark = pytest.mark.mobile

HEIGHT = 800
STATIC_PAGES = [
    "/portal/products/",
    "/portal/products/?view=site",
    "/portal/products/new/",
    "/portal/categories/",
]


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


def _slug(path: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", path.strip("/").lower()) or "root"


def _login(page: Page, base_url: str, creds: tuple[str, str]) -> None:
    _login_as_owner(page, base_url, *creds)
    assert "/accounts/login" not in page.url, f"owner login failed: {page.url}"


def _first_edit_path(page: Page, base_url: str) -> str:
    page.goto(f"{base_url}/portal/products/?view=table", wait_until="networkidle")
    href = page.locator("a.p-edit-link").first.get_attribute("href")
    assert href, "no product in the table: run seed_demo_catalogue first"
    return href


def _check(page: Page, base_url: str, path: str, width: int, shots: Path) -> None:
    errors = _watch_console(page)
    page.goto(f"{base_url}{path}", wait_until="networkidle")
    page.screenshot(path=str(shots / f"catalogue-{_slug(path)}-{width}.png"), full_page=True)
    problems = page.evaluate(CHECK_JS, limits(width, portal=True))
    problems += errors
    assert not problems, f"{path} @ {width}px:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("path", STATIC_PAGES)
def test_catalogue_page_layout(
    new_page, e2e_base_url: str, owner_credentials, screenshot_dir: Path, path: str, width: int
) -> None:
    page = new_page(width)
    _login(page, e2e_base_url, owner_credentials)
    _check(page, e2e_base_url, path, width, screenshot_dir)


@pytest.mark.parametrize("width", WIDTHS)
def test_product_edit_page_layout(
    new_page, e2e_base_url: str, owner_credentials, screenshot_dir: Path, width: int
) -> None:
    page = new_page(width)
    _login(page, e2e_base_url, owner_credentials)
    _check(page, e2e_base_url, _first_edit_path(page, e2e_base_url), width, screenshot_dir)


def test_owner_renames_a_product_and_the_table_shows_it(
    new_page, e2e_base_url: str, owner_credentials
) -> None:
    page = new_page(1280)
    errors = _watch_console(page)
    _login(page, e2e_base_url, owner_credentials)
    edit_path = _first_edit_path(page, e2e_base_url)
    page.goto(f"{e2e_base_url}{edit_path}", wait_until="networkidle")
    italian_tab(page)
    field = page.locator("#id_name_it")
    original = field.input_value()
    renamed = f"{original} E2E"
    try:
        field.fill(renamed)
        with page_change(page):
            page.locator("button[type='submit'][form='product-form']").click()
        assert page.locator("#id_name_it").input_value() == renamed
        page.goto(
            f"{e2e_base_url}/portal/products/?view=table&q={renamed}", wait_until="networkidle"
        )
        assert page.locator("table").first.get_by_text(renamed).count() >= 1
    finally:
        page.goto(f"{e2e_base_url}{edit_path}", wait_until="networkidle")
        italian_tab(page)
        restore = page.locator("#id_name_it")
        if restore.input_value() != original:
            restore.fill(original)
            with page_change(page):
                page.locator("button[type='submit'][form='product-form']").click()
    assert page.locator("#id_name_it").input_value() == original
    assert not errors, errors
