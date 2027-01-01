"""The home page in a real browser: sliding product rows on phones, the Novità tabs, the gift
finder and the order of the sections. Needs the demo catalogue (see test_storefront_ui.py)."""

import re

import pytest
from playwright.sync_api import Browser, Page, expect
from test_mobile_layout import CHECK_JS, _watch_console, limits

pytestmark = pytest.mark.mobile


def _home(browser: Browser, base: str, width: int) -> Page:
    phone = width < 768
    page = browser.new_context(
        viewport={"width": width, "height": 800}, has_touch=phone, is_mobile=phone
    ).new_page()
    page.errors = _watch_console(page)  # type: ignore[attr-defined]
    page.goto(f"{base}/it/", wait_until="networkidle")
    return page


def _problems(page: Page, width: int) -> list[str]:
    return page.evaluate(CHECK_JS, limits(width, portal=False)) + page.errors  # type: ignore[attr-defined]


@pytest.mark.parametrize("width", [360, 390, 641, 768, 1024, 1280, 1920])
def test_home_layout(browser: Browser, e2e_base_url: str, width: int) -> None:
    page = _home(browser, e2e_base_url, width)
    assert not _problems(page, width)
    row = page.locator("#new-block .rows2")
    slides = row.evaluate("e => e.scrollWidth > e.clientWidth + 1")
    if width <= 640:
        assert slides, "the products slide sideways on a phone"
        row.scroll_into_view_if_needed()
        row.evaluate("e => e.scrollTo({left: e.scrollWidth, behavior: 'instant'})")
        expect(row.locator(".pc").last).to_be_in_viewport(ratio=0.01)
    else:
        assert not slides
    trust, cats = page.locator(".trust"), page.locator(".cats")
    assert trust.bounding_box()["y"] < cats.bounding_box()["y"]  # type: ignore[index]
    page.context.close()


def test_chosen_tab_stays_in_view_on_a_phone(browser: Browser, e2e_base_url: str) -> None:
    page = _home(browser, e2e_base_url, 360)
    tab = page.locator("#new-block .new-tabs .chip").last
    name = tab.inner_text()
    tab.click()
    chosen = page.locator("#new-block .new-tabs .chip.on")
    expect(chosen).to_have_text(name)
    expect(chosen).to_be_in_viewport(ratio=0.9)
    assert not _problems(page, 360)
    page.context.close()


def test_gift_finder_opens_the_filtered_shop(browser: Browser, e2e_base_url: str) -> None:
    page = _home(browser, e2e_base_url, 360)
    page.locator(".finder a[href*='price=']").first.click()
    page.wait_for_url(re.compile(r"/it/negozio/\?price="))
    assert page.locator("#shop-grid .pc").count() > 0
    expect(page.locator("input[name=price]:checked")).to_have_count(1)
    page.context.close()
