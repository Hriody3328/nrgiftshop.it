"""Helpers for the product editor in e2e tests."""

from playwright.sync_api import Page


def italian_tab(page: Page) -> None:
    """Open the IT tab of the product details (the editor opens on EN, owner 2026-12-28)."""
    tab = page.locator("#pe-details [data-tab='it']")
    if tab.get_attribute("aria-selected") != "true":
        tab.click()
