"""Playwright mobile layout tests are opt-in: `pytest tests/e2e -m mobile`.

They need a running server (E2E_BASE_URL, default http://localhost:8000) and, for the portal
page, an owner created with `manage.py create_owner` (E2E_OWNER_EMAIL / E2E_OWNER_PASSWORD).
In a plain `pytest` run they are skipped so the unit suite stays green.
"""

import os
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, BrowserContext, Page

SCREENSHOT_DIR = Path(__file__).resolve().parents[2] / ".x" / ".tmp" / "e2e"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "mobile: Playwright layout tests at 360/390/768/1280 px (need a running server)"
    )


def _marker_selected(config: pytest.Config) -> bool:
    return "mobile" in (config.getoption("markexpr", default="") or "")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if _marker_selected(config):
        return
    skip = pytest.mark.skip(reason="e2e tests only run with: pytest tests/e2e -m mobile")
    for item in items:
        if item.get_closest_marker("mobile"):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def e2e_base_url() -> str:
    url = os.environ.get("E2E_BASE_URL", "http://localhost:8000").rstrip("/")
    try:
        urllib.request.urlopen(f"{url}/it/", timeout=5)  # noqa: S310
    except urllib.error.HTTPError:
        pass  # the server answered; the pages themselves are checked by the tests
    except OSError:
        pytest.skip(f"E2E server not reachable at {url}")
    return url


@pytest.fixture(scope="session")
def owner_credentials() -> tuple[str, str]:
    return (
        os.environ.get("E2E_OWNER_EMAIL", "e2e-owner@example.it"),
        os.environ.get("E2E_OWNER_PASSWORD", "E2e-Owner-Pass-12345"),
    )


@pytest.fixture(scope="session")
def screenshot_dir() -> Path:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    return SCREENSHOT_DIR


@pytest.fixture
def make_page(browser: Browser, e2e_base_url: str, owner_credentials) -> Iterator:
    """Factory: a logged-in owner page at the given viewport width (contexts closed afterwards)."""
    from test_mobile_layout import _login_as_owner  # same folder; imported late to avoid a cycle

    contexts: list[BrowserContext] = []

    def _make(width: int, height: int = 900) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": height},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        page = context.new_page()
        _login_as_owner(page, e2e_base_url, *owner_credentials)
        assert "/accounts/login" not in page.url, "owner login failed"
        return page

    yield _make
    for context in contexts:
        context.close()


@pytest.fixture(scope="session")
def customer_credentials() -> tuple[str, str]:
    email = os.environ.get("E2E_CUSTOMER_EMAIL")
    password = os.environ.get("E2E_CUSTOMER_PASSWORD")
    if not email or not password:
        pytest.skip("set E2E_CUSTOMER_EMAIL / E2E_CUSTOMER_PASSWORD (seed: create_demo_customer)")
    return email, password


@pytest.fixture
def make_customer_page(browser: Browser, e2e_base_url: str, customer_credentials) -> Iterator:
    """Factory: a page logged in as the demo customer through the SHOP password form."""
    contexts: list[BrowserContext] = []

    def _make(width: int, height: int = 900) -> Page:
        context = browser.new_context(
            viewport={"width": width, "height": height},
            has_touch=width < 768,
            is_mobile=width < 768,
        )
        contexts.append(context)
        page = context.new_page()
        # every login syncs the wishlist (20 a minute per account): a whole file of logins would
        # run into that limit; test_wishlist_sync_login_and_logout uses its own page
        page.route(
            "**/preferiti/sincronizza/",
            lambda route: route.fulfill(json={"ids": [], "count": 0}),
        )
        page.goto(f"{e2e_base_url}/it/accedi/", wait_until="networkidle")
        if page.locator("details.auth-email[open]").count() == 0:
            page.locator("details.auth-email > summary").click()
        page.fill("#id_login", customer_credentials[0])
        page.fill("#id_password", customer_credentials[1])
        with page.expect_navigation():
            page.locator("details.auth-email form button[type='submit']").click()
        assert "/accedi/" not in page.url, f"customer login failed: {page.url}"
        return page

    yield _make
    for context in contexts:
        context.close()
