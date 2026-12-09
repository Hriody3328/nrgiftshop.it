"""Playwright mobile layout tests are opt-in: `pytest tests/e2e -m mobile`.

They need a running server (E2E_BASE_URL, default http://localhost:8000) and, for the portal
page, an owner created with `manage.py create_owner` (E2E_OWNER_EMAIL / E2E_OWNER_PASSWORD).
In a plain `pytest` run they are skipped so the unit suite stays green.
"""

import os
import urllib.error
import urllib.request
from pathlib import Path

import pytest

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
